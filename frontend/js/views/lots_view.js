window.OALots = {
  props: ["refreshKey"],
  data() { return { rows: [], err: "", ok: "", loading: false, filter: "", busy: 0 }; },
  computed: {
    filtered() {
      const q = this.filter.trim().toLowerCase();
      if (!q) return this.rows;
      return this.rows.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
    },
    closedCount() { return this.rows.filter((r) => r.status === "closed").length; }
  },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      try { this.rows = await OAApi.lots(); this.err = ""; }
      catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    rowClass(row) {
      const s = row.status;
      if (s === "closed") return "row-bad";
      if (s === "sealed" || s === "locked" || s === "posted" || s === "released") return "row-ok";
      if (s === "draft" || s === "open" || s === "running") return "row-warn";
      if (s === "rejected" || s === "voided") return "row-bad";
      return "";
    },
    sealPolicy(row) {
      if (row.status === "closed") return "封样栏封死";
      if (["open", "assaying", "settling"].includes(row.status)) return "可封样";
      return "仅可重开";
    },
    async doClose(row) {
      this.busy = row.id; this.err = ""; this.ok = "";
      try {
        await OAApi.closeLot(row.id);
        this.ok = `矿批 ${row.code} 已关闭，封样栏封死`;
        await this.load();
      } catch (e) { this.err = e.message; }
      finally { this.busy = 0; }
    },
    async doReopen(row) {
      this.busy = row.id; this.err = ""; this.ok = "";
      try {
        await OAApi.reopenLot(row.id, { reason: "复检补封" });
        this.ok = `矿批 ${row.code} 已重开，影子封样可升正`;
        await this.load();
      } catch (e) { this.err = e.message; }
      finally { this.busy = 0; }
    }
  },
  template: `
  <div class="view-lots">
    <div class="view-head">
      <h2 class="section-title">矿批台账</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="msg ok" v-if="ok">{{ ok }}</div>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>mine_name</th><th>ore_kind</th><th>gross_tonnes</th><th>status</th><th>封样闸</th><th>closed_at</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td><td>{{ row.mine_name }}</td><td>{{ row.ore_kind }}</td><td>{{ row.gross_tonnes }}</td><td>{{ row.status }}</td>
            <td><span class="badge" :class="{stub: row.status === 'closed'}">{{ sealPolicy(row) }}</span></td>
            <td>{{ row.closed_at || "—" }}</td>
            <td class="actions">
              <button type="button" class="btn ghost" v-if="['open','assaying','settling'].includes(row.status)" :disabled="busy === row.id" @click="doClose(row)">关批</button>
              <button type="button" class="btn ghost" v-if="row.status === 'closed'" :disabled="busy === row.id" @click="doReopen(row)">重开批</button>
            </td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 已闭批 {{ closedCount }} 条 · 接口 /api/lots</p>
    </div>
    <section class="panel help">
      <h3>业务提示</h3>
      <p>矿批取样后须先封样冻结，才能出具正式品位证并回写交割吨位。</p>
      <p>关批后样流止：closed 矿批封样栏封死，不得新开样票；闭批意图只许影子封样草案，重开批后原子升正。</p>
    </section>
  </div>`
};
