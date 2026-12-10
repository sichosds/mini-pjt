// 서버 연결 상태 안내. 연결이 안 될 때만 경고 줄을 보여 주고, 창이 다시 보이거나 20초마다 다시 확인한다.
import { checkServer } from "./api_client.js";
import { button } from "./ui.js";

/** container 를 상태 줄 자리로 쓴다. {check, stop} 을 돌려준다(check 는 {ok} 를 돌려준다). */
export function mountServerStatus(container) {
  let timer = null, last = true;
  const show = () => {
    container.replaceChildren();
    if (last) return;
    const row = document.createElement("div");
    row.className = "notice";
    row.setAttribute("role", "alert");
    row.innerHTML = `<span class="badge badge--small badge--weak badge--red">주의</span><span>서버에 연결할 수 없어요. 서버가 켜져 있는지 확인해 주세요.</span>`;
    const again = button({ label: "다시 확인", variant: "weak", color: "dark", size: "small", onClick: () => check() });
    again.classList.add("notice__action");
    row.append(again);
    container.append(row);
  };
  const check = async () => {
    const r = await checkServer();
    last = r.ok;
    show();
    clearTimeout(timer);
    if (!r.ok) timer = setTimeout(check, 20000);
    return r;
  };
  window.addEventListener("focus", () => { if (!last) check(); });
  check();
  return { check, stop: () => clearTimeout(timer) };
}
