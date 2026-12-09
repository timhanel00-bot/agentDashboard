/** Files sent with a message (PLAN.md 11.9), each opened from the host's copy in a new tab. */
import { Paperclip } from 'lucide-react';

export interface AttachmentInfo {
  name: string;
  size: number;
  expired?: boolean;
}

export function formatSize(bytes: number): string {
  if (bytes < 1000) return `${bytes} B`;
  if (bytes < 1_000_000) return `${(bytes / 1000).toFixed(bytes < 10_000 ? 1 : 0)} kB`;
  return `${(bytes / 1_000_000).toFixed(bytes < 10_000_000 ? 1 : 0)} MB`;
}

export function attachmentUrl(messageId: string, index: number): string {
  return `/api/messages/${encodeURIComponent(messageId)}/files/${index}`;
}

export function Attachments({ messageId, files }: { messageId: string; files?: AttachmentInfo[] | null }) {
  if (!files?.length) return null;
  return (
    <ul className="ad-attachments" aria-label="attachments" data-testid="attachments">
      {files.map((file, index) => (
        <li key={`${index}-${file.name}`} className="ad-attachments__item">
          <Paperclip size={12} aria-hidden />
          {file.expired ? (
            <span className="ad-attachments__expired" title="Removed to keep attachments within their total size">
              {file.name} (expired)
            </span>
          ) : (
            <a href={attachmentUrl(messageId, index)} target="_blank" rel="noopener noreferrer" title={`Open ${file.name}`}>
              {file.name}
            </a>
          )}
          <span className="ad-attachments__size">{formatSize(file.size)}</span>
        </li>
      ))}
    </ul>
  );
}
