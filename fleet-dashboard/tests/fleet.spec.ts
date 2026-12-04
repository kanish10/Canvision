import { expect, test } from '@playwright/test';
import type { WebSocketRoute } from '@playwright/test';

// Explicit browser-only fixtures; never connected to performance results.
function fixture() {
  const timestamp = Date.now() * 1e6;
  const vehicle = {
    vehicle_id: 'browser-fixture-alpha', session_id: 'test-only', last_sequence: 6,
    last_seen_timestamp_ns: timestamp, frames_per_second: 4,
    baseline_frames_per_second: 4, speed: 12.5, status: 'healthy',
  };
  const alert = {
    id: 'browser-alert-1', vehicle_id: vehicle.vehicle_id, kind: 'rate_drop',
    message: 'Browser test fixture, not measurement data.',
    created_timestamp_ns: timestamp, trigger_timestamp_ns: timestamp,
    last_seen_timestamp_ns: timestamp,
  };
  return { vehicle, alert };
}

test('live snapshots, duplicate alert suppression, filters, and mobile layout', async ({ page }) => {
  const { vehicle, alert } = fixture();
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  let socket: WebSocketRoute;
  // Deliberately stale REST responses arrive after the WebSocket snapshot.
  await page.route('**/api/*', async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 300));
    await route.fulfill({ json: [] });
  });
  await page.routeWebSocket('**/ws', (ws) => {
    socket = ws;
    setTimeout(() => ws.send(JSON.stringify({
      type: 'snapshot', vehicles: [vehicle], alerts: [alert, alert],
    })), 25);
  });
  await page.goto('/');
  await expect(page.locator('tbody tr')).toHaveCount(1);
  await page.waitForTimeout(500);
  await expect(page.locator('tbody tr')).toHaveCount(1);
  await expect(page.locator('.alert-item')).toHaveCount(1);

  await page.getByLabel('Search vehicle ID').fill('not-present');
  await expect(page.getByRole('heading', { name: 'No matching vehicles' })).toBeVisible();
  await page.getByLabel('Search vehicle ID').fill('');
  await page.getByLabel('Filter by vehicle status').selectOption('silent');
  await expect(page.locator('tbody tr')).toHaveCount(0);
  await page.getByLabel('Filter by vehicle status').selectOption('all');
  socket!.send(JSON.stringify({
    type: 'update', vehicles: [{ ...vehicle, status: 'silent', frames_per_second: 0 }],
    alerts: [alert],
  }));
  await expect(page.locator('.badge.silent')).toBeVisible();
  await expect(page.locator('.alert-item')).toHaveCount(1);
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await socket!.close({ code: 1001, reason: 'Fixture disconnect' });
  await expect(page.getByText('Reconnecting to monitor', { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test('honest loading and empty states without invented vehicles or alerts', async ({ page }) => {
  await page.route('**/api/*', (route) => route.fulfill({ json: [] }));
  await page.routeWebSocket('**/ws', (ws) => ws.send(JSON.stringify({
    type: 'snapshot', vehicles: [], alerts: [],
  })));
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'No vehicles observed yet' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'No alerts received' })).toBeVisible();
  await expect(page.locator('tbody tr')).toHaveCount(0);
  await expect(page.locator('.alert-item')).toHaveCount(0);
});
