/**
 * Loads every feature: each `src/features/<name>/index.ts(x)` is imported for its side effects
 * (registry calls). Add a folder, not a line here.
 */
import.meta.glob('./features/*/index.{ts,tsx}', { eager: true });
