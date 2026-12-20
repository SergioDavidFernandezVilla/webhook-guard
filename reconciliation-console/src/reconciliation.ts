import { AsyncPipe, DatePipe } from '@angular/common';
import { HttpClient, HttpParams } from '@angular/common/http';
import { Component, inject } from '@angular/core';
import { NonNullableFormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import {
  catchError, distinctUntilChanged, map, merge, of, shareReplay, startWith,
  Subject, switchMap, timer, withLatestFrom,
} from 'rxjs';

const empty = { orderId: '', delivery: '', ledger: '' };
const orderIdPattern = /^[A-Za-z0-9_-]{1,80}$/;
const labels = { queued: 'Queued', published: 'Published', received: 'Received' } as const;

type Filters = typeof empty;
type Request = Filters & { afterId: string };
interface Order {
  id: string;
  amountMinor: string;
  currency: string;
  delivery: keyof typeof labels;
  ledgerMatches: number;
  createdAt: string;
  queuedAt: string;
  publishedAt: string | null;
  receivedAt: string | null;
}
interface Page {
  items: Order[];
  nextAfterId: string | null;
}
type View =
  | { kind: 'loading' | 'invalid' | 'error'; afterId: string }
  | { kind: 'ready'; afterId: string; page: Page };

@Component({
  selector: 'wg-reconciliation',
  imports: [AsyncPipe, DatePipe, ReactiveFormsModule],
  templateUrl: './reconciliation.html',
})
export class Reconciliation {
  private readonly http = inject(HttpClient);
  private readonly builder = inject(NonNullableFormBuilder);
  readonly labels = labels;
  readonly filters = this.builder.group({
    orderId: ['', [Validators.maxLength(80), Validators.pattern(orderIdPattern)]],
    delivery: '',
    ledger: '',
  });

  private readonly page = new Subject<string>();
  private readonly filterChanges = this.filters.valueChanges.pipe(
    startWith(empty),
    map(() => this.filters.getRawValue()),
    distinctUntilChanged((a, b) => a.orderId === b.orderId && a.delivery === b.delivery && a.ledger === b.ledger),
    shareReplay({ bufferSize: 1, refCount: true }),
  );

  readonly result = merge(
    this.filterChanges.pipe(map(filters => ({ ...filters, afterId: '' }))),
    this.page.pipe(withLatestFrom(this.filterChanges), map(([afterId, filters]) => ({ ...filters, afterId }))),
  ).pipe(switchMap(request => this.fetchPage(request)));

  reset(): void {
    this.filters.reset(empty);
  }

  navigate(afterId = ''): void {
    this.page.next(afterId);
  }

  ledgerLabel(count: number): string {
    if (count === 0) return 'No match';
    if (count === 1) return 'One match';
    return 'Multiple matches';
  }

  private fetchPage(request: Request) {
    const { orderId, delivery, ledger, afterId } = request;
    if (orderId && !orderIdPattern.test(orderId)) {
      return of<View>({ kind: 'invalid', afterId });
    }
    const params = new HttpParams({ fromObject: { orderId, delivery, ledger, afterId } });
    // The outer switchMap cancels an older request as soon as the controls change.
    return timer(160).pipe(
      switchMap(() => this.http.get<Page>('/api/reconciliation/orders', { params, timeout: 10000 })),
      map((page): View => ({ kind: 'ready', afterId, page })),
      startWith<View>({ kind: 'loading', afterId }),
      catchError(() => of<View>({ kind: 'error', afterId })),
    );
  }
}