/**
 * Friendly names for the generated API types (schema.d.ts, produced by `make types`).
 * Never hand-write a type that the backend owns: add the model in Python, run `make types`, and
 * alias it here or in your feature (`components['schemas']['MyModel']`).
 */
import type { components } from './schema';

export type Schemas = components['schemas'];

export type AgentNode = Schemas['AgentNode'];
export type GroupNode = Schemas['GroupNode'];
export type GraphNode = AgentNode | GroupNode;
export type NodeKind = GraphNode['kind'];
export type AgentState = AgentNode['state'];
export type Position = Schemas['Position-Output'];
export type AgentOptions = Schemas['AgentOptions-Output'];
export type Channel = Schemas['Channel'];
export type Edge = Schemas['Edge'];
export type Endpoint = Edge['a'];
export type Port = Schemas['Port'];
export type Network = Schemas['Network'];
export type AgentCreate = Schemas['AgentCreate'];
export type GroupCreate = Schemas['GroupCreate'];
export type NodePatch = Schemas['NodePatch'];
export type EdgeCreate = Schemas['EdgeCreate'];
export type RuntimeInfo = Schemas['RuntimeInfo'];
export type AgentStatus = Schemas['AgentStatus'];
export type TranscriptEntry = Schemas['TranscriptEntry'];
export type QueueEntry = Schemas['QueueEntry'];
export type Project = Schemas['ProjectView'];
export type RuntimeBinding = Schemas['RuntimeBinding'];
export type ForeignNode = Schemas['ForeignNode'];

export function isAgent(node: GraphNode | undefined | null): node is AgentNode {
  return node?.kind === 'agent';
}

export function isGroup(node: GraphNode | undefined | null): node is GroupNode {
  return node?.kind === 'group';
}
