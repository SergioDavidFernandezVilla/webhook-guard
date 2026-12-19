package guard.orders;

import java.util.Map;
import org.apache.kafka.clients.admin.NewTopic;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.util.backoff.FixedBackOff;
import org.springframework.web.bind.annotation.*;

@SpringBootApplication
@EnableScheduling
@RestController
public class Orders {
    private final JdbcTemplate db;

    public Orders(JdbcTemplate db) {
        this.db = db;
    }

    public static void main(String[] args) {
        SpringApplication.run(Orders.class, args);
    }

    @Bean
    NewTopic orderTopic(@Value("${orders.replicas:1}") int replicas) {
        return TopicBuilder.name(OrderRelay.TOPIC).partitions(3).replicas(replicas).build();
    }

    @Bean
    DefaultErrorHandler retry() {
        return new DefaultErrorHandler(new FixedBackOff(1000, FixedBackOff.UNLIMITED_ATTEMPTS));
    }

    record Order(String id, long amountMinor, String currency) {}

    @PostMapping("/orders")
    @Transactional
    public ResponseEntity<Void> create(@RequestBody Order order) {
        if (order.id() == null || !order.id().matches("[A-Za-z0-9_-]{1,80}")
                || order.amountMinor() <= 0 || order.currency() == null
                || !order.currency().matches("[A-Z]{3}")) {
            return ResponseEntity.badRequest().build();
        }
        int inserted = db.update("""
                INSERT INTO purchase_orders(order_id, amount_minor, currency)
                VALUES (?, ?, ?) ON CONFLICT DO NOTHING
                """, order.id(), order.amountMinor(), order.currency());
        if (inserted == 1) {
            db.update("INSERT INTO orders_outbox(order_id) VALUES (?)", order.id());
            return ResponseEntity.status(201).build();
        }
        boolean same = db.queryForObject("""
                SELECT amount_minor = ? AND currency = ? FROM purchase_orders WHERE order_id = ?
                """, Boolean.class, order.amountMinor(), order.currency(), order.id());
        return ResponseEntity.status(same ? 200 : 409).build();
    }

    @GetMapping("/orders/{id}")
    public ResponseEntity<Map<String, Object>> status(@PathVariable String id) {
        var rows = db.queryForList("""
                SELECT o.order_id, o.amount_minor, o.currency, b.published_at, i.received_at,
                       (SELECT count(*) FROM ledger_entries l WHERE l.charge_id = o.order_id
                         AND l.currency = o.currency AND l.amount_minor = o.amount_minor) AS matching_entries
                FROM purchase_orders o JOIN orders_outbox b USING(order_id)
                LEFT JOIN orders_inbox i USING(order_id) WHERE o.order_id = ?
                """, id);
        return rows.isEmpty() ? ResponseEntity.notFound().build() : ResponseEntity.ok(rows.getFirst());
    }
}
