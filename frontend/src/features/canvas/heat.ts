/**
 * Edges by use: thin grey for an edge no message went over yet, then an orange that gets steadily
 * stronger and a line that gets thicker. The scale covers 1 to 10 messages and grows with the
 * busiest edge of the project. Dynamic channels keep their own colour.
 *
 * One hue whose lightness only ever goes one way, so the order also shows with any colour
 * blindness and in greyscale; the thickness says the same without colour. heat.test.ts checks it.
 */
import type { Channel, Edge } from '../../api/types';
import type { Theme } from '../../app/store';

export const MIN_HOTTEST = 10;

export type Rgb = [number, number, number];

// Few to many messages: away from the canvas colour, so darker on light and lighter on dark.
const RAMP: Record<Theme, Rgb[]> = {
  light: [[230, 140, 44], [206, 106, 4], [170, 77, 10], [124, 53, 16], [76, 30, 11]],
  dark: [[155, 72, 25], [197, 101, 29], [228, 141, 52], [242, 189, 115], [252, 233, 194]],
};
// Line width in px at one message and at the most; an unused edge has 2 (canvas.css).
const WIDTH = [2.5, 6];

/** Where `messages` stands on the scale, 0 (one message) to 1 (the most). */
const position = (messages: number, max: number) => (Math.min(messages, max) - 1) / (Math.max(max, 2) - 1);

/** The number of messages at the strong end of the scale. */
export function hottest(
  edges: Iterable<Edge>,
  channels: Record<string, Channel>,
  traffic: Record<string, number>,
): number {
  let max = MIN_HOTTEST;
  for (const e of edges) {
    if (channels[e.channel]?.kind !== 'dynamic') max = Math.max(max, traffic[e.id] ?? 0);
  }
  return max;
}

/** The colour of an edge with `messages`, or undefined (the default grey) without any. */
export function heatColour(messages: number, max: number, theme: Theme): string | undefined {
  if (messages < 1) return undefined;
  const stops = RAMP[theme];
  const at = position(messages, max) * (stops.length - 1);
  const i = Math.min(Math.floor(at), stops.length - 2);
  const mix = stops[i].map((from, c) => Math.round(from + (stops[i + 1][c] - from) * (at - i)));
  return `rgb(${mix.join(', ')})`;
}

export function heatWidth(messages: number, max: number): number | undefined {
  if (messages < 1) return undefined;
  return WIDTH[0] + (WIDTH[1] - WIDTH[0]) * position(messages, max);
}

export function ramp(theme: Theme): string {
  return `linear-gradient(to right, ${RAMP[theme].map((c) => `rgb(${c.join(', ')})`).join(', ')})`;
}
