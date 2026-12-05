/* 罐头杀菌釜台 · 装罐批
 * CR-F11：装罐批页只看齐套印章；看板把草稿装罐与已抽样分轨，
 * 商检影子不得把装罐红灯刷绿。
 */
(function () {
  const api = "/api/cans";
  const title = "装罐批";

  function renderBoardTracks(cards) {
    const box = document.getElementById("track-box");
    if (!box || !cards) return;
    const drafts = cards.filter(c => c.status === "草稿");
    const sampled = cards.filter(c => c.sampled_track);
    box.innerHTML =
      '<p><span class="chip warn">草稿装罐（红灯·禁商检）</span> ' + drafts.length + ' 批</p>' +
      '<ul class="hint-list">' + drafts.map(c => '<li>' + c.batch_no + ' · ' + c.summary_zh + '</li>').join("") + '</ul>' +
      '<p style="margin-top:8px"><span class="chip ok">已抽样轨（齐套集合在册）</span> ' + sampled.length + ' 批</p>' +
      '<ul class="hint-list">' + sampled.map(c => '<li>' + c.batch_no + ' · ' + c.status + '</li>').join("") + '</ul>';
  }

  async function refresh() {
    const rows = await CR.get(api);
    // 装罐批页只看齐套印章：状态列直接呈现主表印章，不掺商检数据
    CR.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "batch_no", "status", "qty"]);
    const sum = await CR.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
    try {
      const board = await CR.get("/api/gate/board");
      renderBoardTracks(board.items || []);
    } catch (_) {}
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
        CR.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
      } catch (ex) {
        // 逆序回刷等守卫错误直接亮红
        CR.flash(ex, true);
      }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const pile = document.getElementById("cross-batch").value.trim();
        const out = await CR.get("/api/gate/snapshot?batch_no=" + encodeURIComponent(pile));
        document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
        const readyBox = document.getElementById("readiness-box");
        if (readyBox) CR.renderReadiness(readyBox, out.readiness);
        const kit = (out.readiness && out.readiness.checks || []).find(c => c.code === "can_kit");
        const stamp = document.getElementById("kit-stamp");
        if (stamp && kit) {
          stamp.innerHTML = kit.ok
            ? '<span class="chip ok">齐套印章在册</span>'
            : '<span class="chip warn">齐套红灯未灭（商检不可反刷）</span>';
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
