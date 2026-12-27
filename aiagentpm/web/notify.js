// Desktop notifications while a dashboard tab is open. The choice and what was already shown stay in this browser.
const ON = "aiagentpm-notify", SEEN = "aiagentpm-notified";
let last = 0, previous, version = 0;

export const supported = () => "Notification" in window;
export const enabled = () => supported() && localStorage.getItem(ON) === "1" && Notification.permission === "granted";

export async function setEnabled(value, request) {
  const ticket = ++version;
  if (!value) {
    localStorage.removeItem(ON);
    localStorage.removeItem(SEEN);
    return false;
  }
  if (!supported() || await Notification.requestPermission() !== "granted") return false;
  // Activate only after a successful baseline, so a failed request never announces the backlog.
  const items = await request("alerts");
  if (ticket !== version) return enabled();
  localStorage.setItem(SEEN,JSON.stringify(items.map(item => item.key)));
  localStorage.setItem(ON,"1");
  return true;
}

function show(title, body, url, tag) {
  const note = new Notification(title,{body,tag,icon:"/logo.svg"});
  note.onclick = () => {
    window.focus();
    history.pushState(null,"",url);
    dispatchEvent(new PopStateEvent("popstate"));
    note.close();
  };
}

export async function check(request, state) {
  // Missed runs can appear with no file change, so also look once a minute.
  if (!enabled() || state === previous && Date.now() - last < 60000) return;
  const ticket = ++version;
  const items = await request("alerts");
  if (!enabled() || ticket !== version) return;
  previous = state;
  last = Date.now();
  const seen = new Set(JSON.parse(localStorage.getItem(SEEN) || "[]"));
  const unseen = items.filter(item => !seen.has(item.key));
  // A new pull request that is already failing needs one notification, not two.
  const replaced = new Set(unseen.map(item => item.replaces));
  const fresh = unseen.filter(item => !replaced.has(item.key));
  localStorage.setItem(SEEN,JSON.stringify(items.map(item => item.key)));
  if (fresh.length > 3) show(`${fresh.length} new items need attention`,fresh.slice(0,3).map(item => item.body).join(" · "),"/","aiagentpm");
  else fresh.forEach(item => show(item.title,item.body,item.url,item.key));
}
