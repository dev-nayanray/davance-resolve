/** Names and small helpers shared by every page that shows the workflow. */

import { useSyncExternalStore } from "react";
import { SERVER_SESSION, getSession, subscribeSession, type Project, type Task } from "./api";

export const STAGE_LABELS: Record<number, string> = {
  1: "Project Intake",
  2: "Media Scan",
  3: "Rights Intake",
  4: "Footage Analysis",
  5: "Editing Plan",
  6: "Editing Plan Approval",
  7: "Resolve Timeline",
  8: "Color",
  9: "Color Approval",
  10: "Fusion",
  11: "Audio",
  12: "Audio Approval",
  13: "Final Rights Review",
  14: "Pre-render QC",
  15: "Render",
  16: "Post-render QC",
  17: "Final Render Approval",
  18: "Thumbnail",
  19: "SEO",
  20: "Social Publishing Package",
  21: "Package Approval",
  22: "Publish Approval",
  23: "Publishing / Manual Delivery",
  24: "Final Delivery",
  // Photo projects
  101: "Photo Intake and Plan",
  102: "Photo Rights",
  103: "Photo Plan Approval",
  104: "Photo Colour",
  105: "Photo Retouching",
  106: "Photo Compositing",
  107: "Photo Design",
  108: "Photo Edit Approval",
  109: "Photo Export",
  110: "Photo QC",
  111: "Photo Final Approval",
  112: "Photo Delivery",
};

/**
 * An older version that a newer one replaced. A step the owner stopped stays
 * current, so it can be tried again, until a newer version of it exists.
 */
export const isReplaced = (task: Task) => task.status === "SUPERSEDED" || (task.status === "CANCELLED" && !task.can_retry);

/** The task that counts for a stage: the newest one that was not replaced. */
export function currentTask(project: Project, stage: number): Task | undefined {
  return (project.tasks || []).filter((t) => t.stage === stage && !isReplaced(t)).at(-1);
}

/** File name of a Windows or POSIX path. */
export const fileName = (path: string) => path.split(/[\\/]/).pop() || path;

export const humanize = (value: string) => value.replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());

export const useSession = () => useSyncExternalStore(subscribeSession, getSession, () => SERVER_SESSION);

/** Hides owner controls from others. The API enforces the same rule. */
export const useIsOwner = () => useSession().role === "owner";

export const money = (usd: number) => (usd === 0 ? "$0" : usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`);
