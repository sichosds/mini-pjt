// 오래 걸리는 리뷰를 기다리는 동안 다른 탭을 봐도 알 수 있게 한다: 탭 제목에 진행 단계, 끝나면 브라우저 알림과 짧은 소리.
// 알림·소리는 사용자가 "끝나면 알려 주기"를 켠 때만 쓴다(브라우저가 사용자 동작 뒤에만 허용).
const PREF = "notify_on";
const baseTitle = document.title;

export const notifySupported = () => typeof Notification === "function";
export const notifyEnabled = () => { try { return localStorage.getItem(PREF) === "1" && notifySupported() && Notification.permission === "granted"; } catch { return false; } };

/** 알림을 켠다(권한 요청 포함). 켜졌으면 true. 반드시 클릭 같은 사용자 동작 안에서 부른다. */
export async function enableNotify() {
  if (!notifySupported()) return false;
  let perm = Notification.permission;
  if (perm === "default") { try { perm = await Notification.requestPermission(); } catch { perm = "denied"; } }
  const ok = perm === "granted";
  try { localStorage.setItem(PREF, ok ? "1" : "0"); } catch { /* 무시 */ }
  if (ok) beep(true);
  return ok;
}

export function disableNotify() { try { localStorage.setItem(PREF, "0"); } catch { /* 무시 */ } }

let audio = null;
/** 짧은 두 음 소리. quiet 면 아주 작게(켰다는 확인용). */
export function beep(quiet = false) {
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === "suspended") audio.resume();
    [660, 880].forEach((hz, i) => {
      const o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime + i * 0.16;
      o.frequency.value = hz; o.type = "sine";
      g.gain.setValueAtTime(quiet ? 0.02 : 0.08, t); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.14);
      o.connect(g); g.connect(audio.destination); o.start(t); o.stop(t + 0.15);
    });
  } catch { /* 소리를 못 내도 무방 */ }
}

/** 탭 제목 앞에 진행 상태를 붙인다. text 가 비면 원래 제목으로. */
export function setTabTitle(text) { document.title = text ? `${text} · ${baseTitle}` : baseTitle; }

/** 리뷰가 끝났을 때: 탭이 가려져 있으면 제목으로 알리고, 알림을 켰다면 브라우저 알림과 소리도 낸다. */
export function announceDone(title, body) {
  if (!document.hidden) { setTabTitle(""); return; }
  setTabTitle("✅ " + title);
  const restore = () => { if (!document.hidden) { setTabTitle(""); document.removeEventListener("visibilitychange", restore); } };
  document.addEventListener("visibilitychange", restore);
  if (!notifyEnabled()) return;
  beep();
  try {
    const n = new Notification(title, { body, tag: "review-done" });
    n.onclick = () => { window.focus(); n.close(); };
  } catch { /* 알림을 못 띄워도 제목은 바뀌었다 */ }
}
