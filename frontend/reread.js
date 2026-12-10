// "다시 읽기" 버튼: 같은 폴더를 새로 읽어(고친 내용 반영) 변경 확인 화면으로 간다. 폴더 선택 창으로 연 경우에만 보인다.
import { rereadFolder, hasRereadableFolder } from "./folder_load.js";
import { button, confirmDialog, loaderBlock, showToast } from "./ui.js";

/** container 에 버튼을 넣는다. hasReview 면 지금 리뷰가 사라진다는 확인을 먼저 묻는다. 버튼을 넣었으면 true. */
export async function mountReread(container, { hasReview = false, size = "small" } = {}) {
  if (!(await hasRereadableFolder())) return false;
  const btn = button({
    label: "다시 읽기", variant: "weak", color: "dark", size,
    onClick: async () => {
      if (hasReview) {
        const ok = await confirmDialog({ title: "폴더를 다시 읽을까요?", description: "고친 내용을 새로 읽어 와요. 지금 리뷰와 추가 질문 내용은 사라지고, 새 리뷰에서 비교할 수 있게 지적 제목만 남겨 둬요.", confirmLabel: "다시 읽기" });
        if (!ok) return;
      }
      const dim = document.createElement("div");
      dim.className = "dialog-dim";
      const box = document.createElement("div");
      box.className = "dialog dialog--busy";
      box.setAttribute("role", "alert");
      const set = (msg) => box.replaceChildren(loaderBlock({ label: "폴더를 다시 읽고 있어요", description: msg }));
      set("");
      document.body.append(dim, box);
      try {
        await rereadFolder(set);
        location.href = "diff.html";
      } catch (e) {
        dim.remove(); box.remove();
        showToast(e && e.message ? e.message : "폴더를 읽지 못했어요");
      }
    },
  });
  container.append(btn);
  return true;
}
