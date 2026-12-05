/* 罐头杀菌釜台 · 商检抽样
 * CR-F11 三板：
 *  1) 锁定未齐套批号强行点抽样单 → 后端拦，flash 亮红（拦阻码置顶）；
 *  2) 商检摘要条置顶展示拒因（reject_strip）；
 *  3) 联读装罐批只看齐套印章（readiness can_kit 红灯）。
 * 草稿偷抽的影子进旁层归档，不在本表叠两行。
 */
(function () {
  const api = "/api/inspections";
  const title = "商检抽样";

  function renderRejectStrip(strip) {
    const box = document.getElementById("reject-strip");
    if (!box) return;
    if (!strip || !strip.length) {
      box.innerHTML = '<span class="chip ok">当前无草稿偷抽拦阻</span>';
      return;
    }
    box.innerHTML = '<p class="muted">拦阻码置顶 · 共 ' + strip.length + ' 组</p>' +
      '<ul class="hint-list">' +
      strip.map(s =>
        '<li><span class="chip warn">' + (s.code || "") + '</span> ' +
        (s.batch_no || "") + ' · 拦 ' + (s.count ?? 0) + ' 次 · ' + (s.last_at || "") +
        '</li>'
      ).join("") + "</ul>";
  }

  async function refresh() {
    const rows = await CR.get(api);
    CR.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "insp_no", "batch_no", "status"]);
    const sum = await CR.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    // 拒因写在商检摘要条、拦阻码置顶
    renderRejectStrip(sum.reject_strip);
  }

  function bind() {
    CR.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => CR.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await CR.post(api, body);
        CR.flash(title + "已写入（齐套闸门放行）", false);
        e.target.reset();
        await refresh();
      } catch (ex) {
        // 未齐套批号强行点抽样单：亮红，拒因含稳定拦阻码
        CR.flash(ex, true);
        await refresh().catch(() => {});
      }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const pile = document.getElementById("cross-batch").value.trim();
        const out = await CR.get("/api/gate/snapshot?batch_no=" + encodeURIComponent(pile));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        const readyBox = document.getElementById("readiness-box");
        if (readyBox) CR.renderReadiness(readyBox, out.readiness);
        // 对照装罐批页只看齐套印章
        const kit = (out.readiness && out.readiness.checks || []).find(c => c.code === "can_kit");
        const stamp = document.getElementById("kit-stamp");
        if (stamp && kit) {
          stamp.innerHTML = kit.ok
            ? '<span class="chip ok">齐套印章在册 · 准抽样</span>'
            : '<span class="chip warn">齐套红灯未灭 · 禁抽样</span>';
        }
      } catch (ex) {
        CR.flash(ex, true);
      }
    };
  }
  function start() {
    bind();
    setTimeout(async () => {
      try {
        await CR.boot(title);
        await refresh();
      } catch (e) {
        CR.flash(e, true);
      }
    }, 50);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
