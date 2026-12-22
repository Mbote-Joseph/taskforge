import { provideZonelessChangeDetection } from '@angular/core';
import { provideHttpClient, withXsrfConfiguration } from '@angular/common/http';
import { bootstrapApplication } from '@angular/platform-browser';
import { App } from './app';

bootstrapApplication(App, {
  providers: [provideZonelessChangeDetection(), provideHttpClient(withXsrfConfiguration({
    cookieName: 'csrftoken', headerName: 'X-CSRFToken',
  }))],
}).catch(console.error);
