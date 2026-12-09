/**
 * The one WebSocket (/ws). Every server event arrives as { type, ts, data }.
 * Do not open more sockets: subscribe through the store (`onEvent` in app/store.ts).
 */
export interface ServerEvent<T = unknown> {
  type: string;
  ts: string;
  data: T;
}

export type ConnectionState = 'connecting' | 'open' | 'closed';

export interface EventConnection {
  close(): void;
}

export function eventsUrl(location: Location = window.location): string {
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${location.host}/ws`;
}

/** Connect with automatic reconnect (1 s, growing to 10 s). */
export function connectEvents(
  onEvent: (event: ServerEvent) => void,
  onState: (state: ConnectionState) => void,
  url: string = eventsUrl(),
): EventConnection {
  let socket: WebSocket | null = null;
  let closed = false;
  let delay = 1000;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const open = () => {
    onState('connecting');
    socket = new WebSocket(url);
    socket.onopen = () => {
      delay = 1000;
      onState('open');
    };
    socket.onmessage = (message) => {
      try {
        onEvent(JSON.parse(message.data as string) as ServerEvent);
      } catch (err) {
        console.error('bad event', err);
      }
    };
    socket.onclose = () => {
      onState('closed');
      if (!closed) {
        timer = setTimeout(open, delay);
        delay = Math.min(delay * 2, 10000);
      }
    };
  };
  open();
  return {
    close() {
      closed = true;
      clearTimeout(timer);
      socket?.close();
    },
  };
}
