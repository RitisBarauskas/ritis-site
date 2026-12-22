import client, { type CaptureResult } from 'posthog-js/dist/module.slim.no-external';
import { posthog } from '../site.config';
import type { Told } from './happened';
import type { Send } from './statistics';

type KeysOf<T> = T extends T ? keyof T : never;

/** What the site itself says of an event. The types keep the list whole. */
const OURS: Record<KeysOf<Told[keyof Told]>, true> = {
  part: true,
  seconds: true,
  to: true,
  format: true,
  last_field: true,
  currency: true,
  reason: true,
  status: true,
};

/** What the library may add. The rest of what it knows does not leave the page. */
const THEIRS = new Set([
  // Without these an event is refused, or its visitor is not told from others.
  'token', 'distinct_id', '$cookieless_mode', '$raw_user_agent', '$host', '$timezone', '$process_person_profile',
  '$insert_id', '$time', '$lib', '$lib_version',
  '$current_url', '$pathname', '$referrer', '$referring_domain',
  'utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term',
  '$browser', '$browser_version', '$browser_language', '$os', '$os_version', '$device_type',
  '$screen_width', '$screen_height', '$viewport_width', '$viewport_height',
  '$pageview_id', '$prev_pageview_id', '$prev_pageview_pathname', '$prev_pageview_duration',
  '$prev_pageview_max_scroll_percentage', '$prev_pageview_max_content_percentage',
]);

/**
 * An address as it may be told. Ours keeps its path and the marks of a campaign: the query of a
 * booking page is the booking's number. Of another site only its name is told.
 */
export function tellable(address: string): string {
  if (!URL.canParse(address)) return address; // «$direct»: came from nowhere
  const { origin, pathname, searchParams } = new URL(address);
  if (origin !== window.location.origin) return `${origin}/`;
  const marks = new URLSearchParams([...searchParams].filter(([name]) => name.startsWith('utm_')));
  return `${origin}${pathname}${marks.size ? `?${marks}` : ''}`;
}

function onlyTellable(event: CaptureResult | null): CaptureResult | null {
  if (!event) return null;
  const properties = Object.fromEntries(Object.entries(event.properties).filter(([name]) => name in OURS || THEIRS.has(name)));
  for (const name of ['$current_url', '$referrer']) {
    if (typeof properties[name] === 'string') properties[name] = tellable(properties[name]);
  }
  return { uuid: event.uuid, event: event.event, timestamp: event.timestamp, properties };
}

export function connect(): Send {
  client.init(posthog.key, {
    api_host: posthog.host,
    // Nothing is stored on the device: PostHog tells visitors apart on its side.
    cookieless_mode: 'always',
    person_profiles: 'never',
    before_send: onlyTellable,
    // The site names what it counts (Told); the project's settings turn nothing on.
    autocapture: false,
    capture_pageview: false,
    capture_pageleave: false,
    capture_heatmaps: false,
    capture_dead_clicks: false,
    capture_performance: false,
    capture_exceptions: false,
    disable_session_recording: true,
    disable_surveys: true,
    advanced_disable_flags: true,
    disable_external_dependency_loading: true,
  });
  // With any option an event skips the library's queue. The queue is what a closing page hands to the
  // browser to deliver; a request of its own would die with the page.
  return (event, about, at) => void client.capture(event, { ...about }, at && { timestamp: at });
}
