import { useEffect } from "react";

// ADR-028 Phase 3 iter 97 — reusable document.title hook.
//
// Every top-level route component calls this with its section name so that
// operators running multiple SEAL windows (or using browser history / OS tab
// switcher) can distinguish them. Iter 96 solved this for the Observability
// shell via a bespoke useEffect; this hook generalises the pattern.
//
// No restore-on-unmount: once every route sets its own title on mount, the
// next navigation's mount-effect sets the correct new title and the gap
// doesn't matter. (Observability keeps its iter-96 cleanup because it is the
// one screen where the title changes *without* a route change — on tab
// click — and wants to restore the pre-`/observability` title on leave.)
export default function usePageTitle(title) {
  useEffect(() => {
    document.title = title ? `SEAL — ${title}` : "SEAL";
  }, [title]);
}
