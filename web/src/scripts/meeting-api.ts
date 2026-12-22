import type { Locale } from '../i18n/locales';
import { ApiError, ask } from './api';

export interface MeetingRequest {
  /** The format the visitor came for; null when they have not chosen. */
  format: string | null;
  name: string;
  contact: string;
  convenient_time: string;
  about: string;
  language: Locale;
  website: string; // honeypot: stays empty for people
}

/** Resolves once the owner has the request: the API keeps it nowhere and answers only then. */
export async function requestMeeting(request: MeetingRequest): Promise<void> {
  const { status } = await ask('/api/meetings', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
  });
  // Some other server's «OK» is not the API's word.
  if (status !== 204) throw new ApiError('server');
}
