import { beforeEach, describe, expect, it } from 'vitest';
import { needsUser, orderAt, taskOfGroup, useBoard, type TaskView } from './store';

const view = (id: string, fields: Partial<TaskView>) => ({ id, state: 'running', group: null, attention: 0, ...fields }) as TaskView;

beforeEach(() => useBoard.setState({ tasks: {}, selected: null }));

it('follows board events', () => {
  const { apply } = useBoard.getState();
  apply({ type: 'board.updated', ts: '', data: view('t1', { group: 'g1' }) });
  apply({ type: 'board.updated', ts: '', data: view('t2', { group: 'g2', state: 'done' }) });
  expect(Object.keys(useBoard.getState().tasks)).toEqual(['t1', 't2']);
  expect(taskOfGroup(useBoard.getState().tasks, 'g1')?.id).toBe('t1');
  expect(taskOfGroup(useBoard.getState().tasks, 'g2')).toBeUndefined(); // done items carry no group
  useBoard.setState({ selected: 't1' });
  apply({ type: 'board.deleted', ts: '', data: { id: 't1' } });
  expect(Object.keys(useBoard.getState().tasks)).toEqual(['t2']);
  expect(useBoard.getState().selected).toBeNull();
});

it('counts what needs the user', () => {
  expect(needsUser(view('a', { state: 'review' }))).toBe(true);
  expect(needsUser(view('b', { attention: 2 }))).toBe(true);
  expect(needsUser(view('c', { attention: 2, state: 'done' }))).toBe(false);
  expect(needsUser(view('d', {}))).toBe(false);
});

describe('orderAt', () => {
  const t = (id: string, order: number) => ({ id, order }) as unknown as TaskView;
  const list = [t('a', 0), t('b', 1), t('c', 2)];
  it('puts an item between its new neighbours', () => {
    expect(orderAt(list, 'c', 'b', false)).toBe(0.5); // c before b
    expect(orderAt(list, 'a', 'b', true)).toBe(1.5); // a after b
    expect(orderAt(list, 'c', 'a', false)).toBe(-1); // to the front
    expect(orderAt(list, 'a', 'c', true)).toBe(3); // to the end
    expect(orderAt(list, 'a', 'zz', true)).toBeNull();
  });
});
