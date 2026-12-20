package guard.orders;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;

import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Repository;

@Repository
public class ReconciliationStore {
    private static final int PAGE_SIZE = 50;
    private static final String PAGE = """
            WITH orders AS (
                SELECT o.order_id, o.amount_minor, o.currency, o.created_at,
                       b.queued_at, b.published_at, i.received_at,
                       CASE WHEN i.received_at IS NOT NULL THEN 'received'
                            WHEN b.published_at IS NOT NULL THEN 'published'
                            ELSE 'queued' END AS delivery,
                       (SELECT count(*) FROM ledger_entries l WHERE l.charge_id = o.order_id
                         AND l.currency = o.currency AND l.amount_minor = o.amount_minor) AS matches
                  FROM purchase_orders o
                  JOIN orders_outbox b USING (order_id)
                  LEFT JOIN orders_inbox i USING (order_id)
                 WHERE o.order_id > :afterId
                   AND (:orderId = '' OR o.order_id = :orderId)
            )
            SELECT * FROM orders
             WHERE (:delivery = '' OR delivery = :delivery)
               AND CASE :ledger
                   WHEN 'missing' THEN matches = 0
                   WHEN 'matched' THEN matches = 1
                   WHEN 'multiple' THEN matches > 1
                   ELSE true END
             ORDER BY order_id LIMIT :limit
            """;

    private final NamedParameterJdbcTemplate jdbc;

    public ReconciliationStore(NamedParameterJdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public record OrderView(String id, String amountMinor, String currency, String delivery,
                            long ledgerMatches, Instant createdAt, Instant queuedAt,
                            Instant publishedAt, Instant receivedAt) {}

    public record Page(List<OrderView> items, String nextAfterId) {}

    public Page page(String orderId, String delivery, String ledger, String afterId) {
        var arguments = Map.of("orderId", orderId, "delivery", delivery, "ledger", ledger,
                               "afterId", afterId, "limit", PAGE_SIZE + 1);
        var rows = jdbc.query(PAGE, arguments, (row, index) -> new OrderView(
                row.getString("order_id"), row.getString("amount_minor"), row.getString("currency"),
                row.getString("delivery"), row.getLong("matches"), instant(row, "created_at"),
                instant(row, "queued_at"), instant(row, "published_at"), instant(row, "received_at")));
        if (rows.size() <= PAGE_SIZE) {
            return new Page(rows, null);
        }
        return new Page(List.copyOf(rows.subList(0, PAGE_SIZE)), rows.get(PAGE_SIZE - 1).id());
    }

    private static Instant instant(ResultSet row, String column) throws SQLException {
        var value = row.getObject(column, OffsetDateTime.class);
        return value == null ? null : value.toInstant();
    }
}