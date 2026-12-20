import { provideHttpClient } from '@angular/common/http';
import { bootstrapApplication } from '@angular/platform-browser';
import { Reconciliation } from './reconciliation';

void bootstrapApplication(Reconciliation, { providers: [provideHttpClient()] });