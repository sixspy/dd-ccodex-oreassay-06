window.OASamples = {
  props: ["refreshKey"],
  data() { return { rows: [], shadows: [], err: "", ok: "", loading: false, filter: "", busy: 0 }; },
  computed: {
    filtered() {
      const q = this.filter.trim().toLowerCase();
      if (!q) return this.rows;
      return this.rows.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
    },
    lotState() {
      const m = {};
      this.rows.forEach((r) => { m[r.lot_id] = r.lot_closed ? "closed" : "open"; });
      return m;
    }
  },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      try {
        const [rows, sh] = await Promise.all([OAApi.samples(), OAApi.shadowSeals()]);
        this.rows = rows; this.shadows = sh; this.err = "";
      } catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    lotClosed(row) { return row.lot_status === "closed"; },
    canFormal(row) { return !this.lotClosed(row); },
    canShadow(row) { return this.lotClosed(row) && !this.shadowFor(row.id); },
    shadowFor(sampleId) { return this.shadows.find((s) => s.sample_id === sampleId && s.status === "shadow"); },
    rowClass(row) {
      const s = row.status;
      if (this.lotClosed(row) && s === "draft") return "row-bad";
      if (s === "sealed") return "row-ok";
      if (s === "draft") return "row-warn";
      if (s === "rejected") return "row-bad";
      return "";
    },
    async doSeal(row) {
      this.busy = row.id; this.err = ""; this.ok = "";
      try {
        await OAApi.sealSample(row.id);
        this.ok = `样票 ${row.code} 已正式封样`;
        await this.load();
      } catch (e) { this.err = e.message; }
      finally { this.busy = 0; }
    },
    async doShadow(row) {
      this.busy = row.id; this.err = ""; this.ok = "";
      try {
        const res = await OAApi.sealShadow(row.id);
        this.ok = `关批矿批 ${res.lot_code}：已落影子封样草案 ${res.shadow_draft.code}，正式样区零改`;
        await this.load();
      } catch (e) { this.err = e.message; }
      finally { this.busy = 0; }
    },
    async doPromote(sh) {
      this.busy = sh.id; this.err = ""; this.ok = "";
      try {
        await OAApi.promoteShadow(sh.id);
        this.ok = `影子草案 ${sh.code} 已原子升正为正式封样`;
        await this.load();
      } catch (e) { this.err = e.message; }
      finally { this.busy = 0; }
    }
  },
  template: `
  <div class="view-samples">
    <div class="view-head">
      <h2 class="section-title">封样台账</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="msg ok" v-if="ok">{{ ok }}</div>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>lot_code</th><th>status</th><th>weight_kg</th><th>sealed_at</th><th>封样闸</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td><td>{{ row.lot_code }}</td><td>{{ row.status }}</td><td>{{ row.weight_kg }}</td><td>{{ row.sealed_at || "—" }}</td>
            <td><span class="badge" :class="{stub: lotClosed(row)}">{{ lotClosed(row) ? "闭批封死" : "可封样" }}</span></td>
            <td class="actions">
              <template v-if="row.status === 'draft'">
                <button type="button" class="btn ghost" v-if="canFormal(row)" :disabled="busy === row.id" @click="doSeal(row)">正式封样</button>
                <button type="button" class="btn ghost" v-if="canShadow(row)" :disabled="busy === row.id" @click="doShadow(row)">影子封样草案</button>
                <span class="muted" v-if="lotClosed(row)">正式封样已拒写</span>
              </template>
            </td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/samples</p>
    </div>
    <section class="panel" v-if="shadows.length">
      <h3>影子封样草案（闭批意图 · 正式样区零改）</h3>
      <table class="data-table">
        <thead><tr><th>code</th><th>sample_code</th><th>lot_code</th><th>status</th><th>drafted_at</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="sh in shadows" :key="sh.id">
            <td>{{ sh.code }}</td><td>{{ sh.sample_code }}</td><td>{{ sh.lot_code }}</td><td>{{ sh.status }}</td><td>{{ sh.drafted_at }}</td>
            <td><button type="button" class="btn ghost" v-if="sh.status === 'shadow'" :disabled="busy === sh.id" @click="doPromote(sh)">升正</button></td>
          </tr>
        </tbody>
      </table>
    </section>
    <section class="panel help">
      <h3>业务提示</h3>
      <p>矿批取样后须先封样冻结，才能出具正式品位证并回写交割吨位。</p>
      <p>关批矿批封样栏封死：正式封样整笔拒写回滚，不闪绿；须补封时只落影子草案，重开批后原子升正。</p>
    </section>
  </div>`
};
