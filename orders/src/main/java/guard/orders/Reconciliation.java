package guard.orders;

import java.util.Set;
import java.util.regex.Pattern;

import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
public class Reconciliation {
    private static final Pattern ORDER_ID = Pattern.compile("[A-Za-z0-9_-]{1,80}");
    private static final Set<String> DELIVERY = Set.of("", "queued", "published", "received");
    private static final Set<String> LEDGER = Set.of("", "missing", "matched", "multiple");

    private final ReconciliationStore store;

    public Reconciliation(ReconciliationStore store) {
        this.store = store;
    }

    @GetMapping("/reconciliation/orders")
    public ResponseEntity<ReconciliationStore.Page> orders(
            @RequestParam(defaultValue = "") String orderId,
            @RequestParam(defaultValue = "") String delivery,
            @RequestParam(defaultValue = "") String ledger,
            @RequestParam(defaultValue = "") String afterId) {
        if (!validId(orderId) || !validId(afterId) || !DELIVERY.contains(delivery) || !LEDGER.contains(ledger)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid order filter");
        }

        return ResponseEntity.ok()
                .cacheControl(CacheControl.noStore())
                .body(store.page(orderId, delivery, ledger, afterId));
    }

    private static boolean validId(String value) {
        return value.isEmpty() || ORDER_ID.matcher(value).matches();
    }
}