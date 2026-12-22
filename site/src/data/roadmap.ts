/**
 * The roadmap, read from docs/roadmap.yml when the site is built (the same file generates the roadmap
 * block of the README). Edit the YAML file, never this module.
 */
import { parse } from 'yaml'
import source from '../../../docs/roadmap.yml?raw'

export interface Status {
  id: string
  name: string
  description: string
}
export interface Milestone {
  id: string
  version: string
  title: string
  current?: boolean
  goal: string
  items: string[]
  exit: string
}
export interface Feature {
  id: string
  name: string
  level: string
  next: string
  check: string
}
export interface Area {
  id: string
  name: string
  features: Feature[]
}
interface Roadmap {
  intro: string
  levels: Status[]
  statuses: Status[]
  milestones: Milestone[]
  areas: Area[]
}

export const roadmap = parse(source) as Roadmap

/** Every status, from the most to the least validated: V3, V2, V1, V0, then not verified and planned. */
export const statuses: Status[] = [...roadmap.levels].reverse().concat(roadmap.statuses)
export const isLevel = (id: string) => roadmap.levels.some((l) => l.id === id)
export const statusOf = (id: string) => statuses.find((s) => s.id === id)!
/** Badge text: the level id (V1) or the status name (Planned). */
export const tagOf = (id: string) => (isLevel(id) ? id : statusOf(id).name)

export const features: Feature[] = roadmap.areas.flatMap((a) => a.features)

export function countBy(list: Feature[]): Map<string, number> {
  const out = new Map(statuses.map((s) => [s.id, 0]))
  for (const f of list) out.set(f.level, (out.get(f.level) ?? 0) + 1)
  return out
}

export const currentMilestone = roadmap.milestones.find((m) => m.current) ?? roadmap.milestones[0]
