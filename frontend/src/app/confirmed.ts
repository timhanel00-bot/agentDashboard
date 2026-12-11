/**
 * Requests the server answers with 409 and `needs_confirm` until the user agreed to what its
 * message describes (e.g. closing compute bridges).
 */
import { ApiError } from '../api/client';
import { confirmAction } from '../ui/confirm';

function question(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  try {
    const detail = JSON.parse(error.message) as { needs_confirm?: boolean; message?: string };
    return detail.needs_confirm ? (detail.message ?? '') : null;
  } catch {
    return null;
  }
}

/** Runs `request`, again with `true` after the user confirmed. Null when they declined. */
export async function confirmed<T>(
  title: string,
  confirmLabel: string,
  request: (confirm: boolean) => Promise<T>,
): Promise<T | null> {
  try {
    return await request(false);
  } catch (error) {
    const body = question(error);
    if (body === null) throw error;
    return (await confirmAction({ title, body, confirmLabel })) ? request(true) : null;
  }
}
