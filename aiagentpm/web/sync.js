// Idle tabs need only a small status check. Faster checks are limited to active jobs.
export function monitorSync(request, refresh, alerts) {
  const tag = document.querySelector("#sync-status");
  const button = document.querySelector("#refresh");
  let timer, version = 0, previous, lastCheck;
  async function poll() {
    clearTimeout(timer);
    const ticket = ++version;
    let delay = 15000;
    try {
      const {repositories,active,interval,writes} = await request("status");
      if (ticket!==version) return;
      if (!active) alerts.check(request,JSON.stringify([writes,repositories.map(r=>r.generation)])).catch(()=>{});
      const failed = repositories.some(r=>r.status==="unavailable");
      const pending = repositories.some(r=>r.status==="new" || !r.synced_at);
      const late = interval && repositories.some(r=>Date.now()-Date.parse(r.synced_at)>(interval+30)*1000);
      tag.dataset.state = active ? "busy" : failed || late ? "error" :
        repositories.length && !pending && interval ? "ready" : "idle";
      tag.lastElementChild.textContent = active ? "Syncing…" : failed ? "Sync issue" :
        !repositories.length ? "No repositories" : pending ? "Not synced" :
        !interval ? "Manual sync" : late ? "Sync overdue" : "Synced";
      button.disabled = active;
      delay = active ? 800 : interval ? Math.min(15000,interval*1000) : 30000;
      const current = JSON.stringify([writes,interval,repositories.map(({synced_at,...content})=>content)]);
      const checked = JSON.stringify(repositories.map(r=>r.synced_at));
      if (active) {
        if (previous===undefined) previous = null;
        return;
      }
      if (document.hidden) return;
      if (previous!==undefined && (current!==previous || checked!==lastCheck)) {
        if (!await refresh(current!==previous)) {
          delay = 3000;
          return;
        }
      }
      previous = current;
      lastCheck = checked;
    } catch {
      if (ticket!==version) return;
      tag.dataset.state = "error";
      tag.lastElementChild.textContent = "Connection lost";
      button.disabled = false;
    } finally {
      // Hidden tabs keep polling only when notifications are on.
      if (ticket===version && (!document.hidden || alerts.enabled())) timer = setTimeout(poll,delay);
    }
  }
  document.addEventListener("visibilitychange",()=>{
    if (document.hidden && alerts.enabled()) return;
    clearTimeout(timer);
    if (!document.hidden) poll();
  });
  return poll;
}
