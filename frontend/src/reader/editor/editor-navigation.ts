/**
 * Editor page navigation must never drop edits: wait for any autosave already in flight, save
 * remaining changes, and only navigate once everything saved. A failed save or a revision conflict
 * keeps the editor on the current page (the editor's own error UI explains why).
 */
export async function saveThenNavigate(steps: {
  inFlight: () => Promise<boolean> | null;
  isDirty: () => boolean;
  save: () => Promise<boolean>;
  navigate: () => void | Promise<void>;
}): Promise<boolean> {
  const pending = steps.inFlight();
  if (pending && !(await pending)) return false;
  if (steps.isDirty() && !(await steps.save())) return false;
  await steps.navigate();
  return true;
}
