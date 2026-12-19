package guard.orders;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

/**
 * Transactional outbox relay and idempotent inbox consumer for order events.
 *
 * <p>Publisher: claims up to {@value #BATCH_SIZE} unpublished outbox rows with
 * {@code FOR UPDATE SKIP LOCKED}, sends each order id to Kafka, waits for every
 * broker acknowledgement within a bounded timeout, and only then marks the rows as
 * published in a single JDBC batch. Any failure throws and rolls back the
 * transaction, releasing the row locks so a later run retries (at-least-once).
 *
 * <p>Consumer: inserts the order id into the inbox with {@code ON CONFLICT DO NOTHING},
 * so redeliveries and publisher retries produce exactly one inbox row.
 *
 * <p>Logging records counts only; order ids and payloads are never logged.
 */
@Component
public class OrderRelay {

    static final String TOPIC = "wg.orders.v1";
    static final String GROUP_ID = "wg-receipts-v1";
    static final int BATCH_SIZE = 100;

    private static final Logger log = LoggerFactory.getLogger(OrderRelay.class);

    private static final String SELECT_PENDING_SQL = """
            SELECT order_id
              FROM orders_outbox
             WHERE published_at IS NULL
             ORDER BY queued_at, order_id
             LIMIT ?
               FOR UPDATE SKIP LOCKED
            """;

    private static final String MARK_PUBLISHED_SQL = """
            UPDATE orders_outbox
               SET published_at = now()
             WHERE order_id = ?
               AND published_at IS NULL
            """;

    private static final String INSERT_INBOX_SQL = """
            INSERT INTO orders_inbox (order_id)
            VALUES (?)
            ON CONFLICT (order_id) DO NOTHING
            """;

    private final JdbcTemplate jdbcTemplate;
    private final KafkaTemplate<String, String> kafkaTemplate;
    private final Duration sendTimeout;

    public OrderRelay(
            JdbcTemplate jdbcTemplate,
            KafkaTemplate<String, String> kafkaTemplate,
            @Value("${guard.orders.relay.send-timeout:PT10S}") Duration sendTimeout) {
        if (sendTimeout.isNegative() || sendTimeout.isZero()) {
            throw new IllegalArgumentException("guard.orders.relay.send-timeout must be positive");
        }
        this.jdbcTemplate = jdbcTemplate;
        this.kafkaTemplate = kafkaTemplate;
        this.sendTimeout = sendTimeout;
    }

    /**
     * Publishes one batch of pending outbox rows. Runs in a single JDBC transaction so
     * that row locks are held until the batch is either fully marked or rolled back.
     */
    @Scheduled(
            fixedDelayString = "${guard.orders.relay.fixed-delay:PT1S}",
            initialDelayString = "${guard.orders.relay.initial-delay:PT5S}")
    @Transactional(transactionManager = "transactionManager", rollbackFor = Exception.class, timeout = 60)
    public void relayPending() {
        List<String> orderIds = jdbcTemplate.queryForList(SELECT_PENDING_SQL, String.class, BATCH_SIZE);
        if (orderIds.isEmpty()) {
            return;
        }

        List<CompletableFuture<SendResult<String, String>>> futures = new ArrayList<>(orderIds.size());
        for (String orderId : orderIds) {
            futures.add(kafkaTemplate.send(TOPIC, orderId, orderId));
        }

        awaitAll(futures);

        int[][] counts = jdbcTemplate.batchUpdate(
                MARK_PUBLISHED_SQL, orderIds, orderIds.size(), (ps, orderId) -> ps.setString(1, orderId));
        verifyAllMarked(counts, orderIds.size());

        log.info("orders outbox batch published: topic={} count={}", TOPIC, orderIds.size());
    }

    /**
     * Records receipt of an order event. Duplicate deliveries are absorbed by the
     * primary key; a missing or blank id throws so the container error handler applies.
     */
    @KafkaListener(topics = TOPIC, groupId = GROUP_ID)
    @Transactional(transactionManager = "transactionManager", rollbackFor = Exception.class)
    public void onOrders(List<ConsumerRecord<String, String>> records) {
        for (var record : records) {
            String id = record.value();
            if (id == null || id.isBlank() || !id.equals(record.key())) {
                throw new IllegalArgumentException("Invalid order event at partition "
                        + record.partition() + " offset " + record.offset());
            }
        }
        jdbcTemplate.batchUpdate(INSERT_INBOX_SQL, records, 250,
                (statement, record) -> statement.setString(1, record.value()));
    }

    private void awaitAll(List<CompletableFuture<SendResult<String, String>>> futures) {
        CompletableFuture<Void> all = CompletableFuture.allOf(futures.toArray(CompletableFuture[]::new));
        try {
            all.get(sendTimeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            cancelPending(futures);
            throw new IllegalStateException("interrupted while awaiting kafka acknowledgements", e);
        } catch (TimeoutException e) {
            cancelPending(futures);
            throw new IllegalStateException(
                    "timed out awaiting kafka acknowledgements after " + sendTimeout + " for " + futures.size()
                            + " records",
                    e);
        } catch (ExecutionException e) {
            cancelPending(futures);
            throw new IllegalStateException("kafka send failed for outbox batch", e.getCause());
        }
    }

    private static void cancelPending(List<CompletableFuture<SendResult<String, String>>> futures) {
        for (CompletableFuture<SendResult<String, String>> future : futures) {
            if (!future.isDone()) {
                future.cancel(false);
            }
        }
    }

    private static void verifyAllMarked(int[][] counts, int expected) {
        int marked = 0;
        for (int[] batch : counts) {
            for (int count : batch) {
                if (count == java.sql.Statement.SUCCESS_NO_INFO) {
                    marked++;
                } else if (count == 1) {
                    marked++;
                } else {
                    throw new IllegalStateException(
                            "outbox mark-published affected " + count + " rows; expected 1");
                }
            }
        }
        if (marked != expected) {
            throw new IllegalStateException(
                    "outbox mark-published updated " + marked + " of " + expected + " rows");
        }
    }
}
