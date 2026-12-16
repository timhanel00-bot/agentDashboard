/** Repos (PLAN.md 11.10): the generated types under short names. */
import type { Schemas } from '../../api/types';

export type Repo = Schemas['Repo'];
export type RepoShare = Schemas['RepoShare'];
export type RepoShareCreate = Schemas['RepoShareCreate'];
export type ShareLevel = Schemas['ShareLevel'];
export type ShareForm = RepoShare['form'];
export type Branch = Schemas['Branch'];
export type Branches = Schemas['Branches'];
export type PublishRequest = Schemas['PublishRequest'];
export type PublishStatus = PublishRequest['status'];
export type ChangeRequest = Schemas['ChangeRequest'];
export type ForgeRepoRequest = Schemas['ForgeRepoRequest'];
export type PublishBody = Schemas['PublishBody'];
export type RepoCreate = Schemas['RepoCreate'];
export type RepoPatch = Schemas['RepoPatch'];
export type RepoStatus = Repo['status'];
