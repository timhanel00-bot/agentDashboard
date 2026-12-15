/**
 * Guidance every agent gets in its instructions, whatever its CLI or vendor (PLAN.md 9.8): the
 * dashboard-wide text and, after it, the project's. Saved when the field loses focus; running
 * agents read it when their session starts next.
 */
import { useEffect, useState } from 'react';
import { Field, TextArea } from '../../ui';

export function GuidanceField({
  value,
  onCommit,
  label,
  hint,
}: {
  value: string;
  onCommit: (text: string) => Promise<void> | void;
  label: string;
  hint: string;
}) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  return (
    <Field label={label} hint={hint}>
      {(id) => (
        <TextArea
          id={id}
          rows={6}
          maxLength={20000}
          value={text}
          placeholder="Plain Markdown, for every agent CLI alike."
          onChange={(event) => setText(event.target.value)}
          onBlur={() => {
            if (text.trim() !== value.trim()) void onCommit(text);
          }}
        />
      )}
    </Field>
  );
}
