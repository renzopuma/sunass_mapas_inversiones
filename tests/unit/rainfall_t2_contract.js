"use strict";

// Contrato de presentación del monitor de lluvia (layer-rainfall.js): join por node_id FORMA, ventanas, cero vs NULL,
// clases, N2 solo con ancestro y una sola petición batch por nivel/fecha. Se ejecuta con `node tests/unit/rainfall_t2_contract.js`.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "../..");
const appStateSource = fs.readFileSync(
  path.join(root, "frontend/js/core/app-state.js"),
  "utf8"
);
const source = fs.readFileSync(
  path.join(root, "frontend/js/map/layers/layer-rainfall.js"),
  "utf8"
);
const context = { window: {}, URLSearchParams, Intl, console };
vm.runInNewContext(appStateSource, context, { filename: "app-state.js" });
vm.runInNewContext(source, context, { filename: "layer-rainfall.js" });
const rain = context.window.OlmoRainfall;

assert(rain, "la capa debe exponer su contrato de presentación");
assert.equal(rain.DEFAULT_DATE, "latest", "la fecha por defecto es la última publicada, no una fecha fija");
assert.equal(rain.DEFAULT_METRIC, "classification");
assert.deepEqual(Array.from(rain.WINDOWS), [1, 7, 15, 30]);
assert.deepEqual(Array.from(rain.MAP_LEVELS), ["t2-n1", "t2-n1_5", "t2-n2"]);

const win = (value, pct, cls, extra) => ({
  value_mm: value, baseline: 10, anomaly: value === null ? null : value - 10, anomaly_pct: pct, ratio: null,
  percentile: extra && extra.percentile !== undefined ? extra.percentile : 50, zscore: 0, classification: cls,
  quality: "VALID", valid_area_pct: 100, missing_reason: null
});
const payload = {
  fecha: "2026-11-10", level: "t2-n1",
  nodos: [
    { node_id: "AMAZONAS_1", parent_node_id: "AMAZONAS", estado: "lluvia_intensa", severidad: 2, poblacion: 1200,
      product: "CHIRPS-v3.0-daily-sat", baseline_product: "CHIRPS-v3.0-daily-sat",
      windows: { "7": win(40, 300, "lluvia_intensa"), "30": win(0, -100, "sequia_severa", { percentile: 2 }) } },
    { node_id: "AMAZONAS_2", parent_node_id: "AMAZONAS", estado: "sin_dato", severidad: 0, poblacion: null,
      windows: { "7": win(null, null, "sin_dato", { percentile: null }) } }
  ],
  resumen: { nodos: 2, por_estado: { lluvia_intensa: { nodos: 1, poblacion: 1200 }, sin_dato: { nodos: 1, poblacion: 0 } }, poblacion_en_alerta: 1200, poblacion_total: 1200 }
};

rain.setRows(payload, "t2-n1");
assert.equal(rain.getRow("AMAZONAS_1").value_mm, 40, "ventana por defecto = 7 días");
assert.equal(rain.getRow("AMAZONAS_2").value_mm, null, "NULL permanece NULL");
assert.equal(rain.getRow("AMAZONAS_3"), null, "una ausencia de fila no se convierte en valor");
rain.setWindow(30);
assert.equal(rain.getRow("AMAZONAS_1").value_mm, 0, "0 medido no se convierte en missing al cambiar de ventana");
assert.equal(rain.getRow("AMAZONAS_1").classification, "sequia_severa");
assert.equal(rain.getRow("AMAZONAS_2"), null, "sin la ventana 30 no hay fila, no hay cero");
rain.setWindow(7);

assert.equal(rain.colorForValue("lluvia_intensa", null, "classification"), rain.CLASSES.lluvia_intensa.color);
assert.equal(rain.colorForValue("no_existe", null, "classification"), rain.MISSING_COLOR);
const style = rain.styleFor({ properties: { id_nodo: "AMAZONAS_1" } }, { weight: 2 });
assert.equal(style.fillColor, rain.CLASSES.lluvia_intensa.color);
assert.equal(style.weight, 2, "conserva el contorno del estilo base (geometría original)");
const missingStyle = rain.styleFor({ properties: { id_nodo: "AMAZONAS_3" } }, {});
assert.equal(missingStyle.fillColor, rain.MISSING_COLOR);

rain.setMetric("anomaly_pct");
const scale = rain.scaleFor(rain.selectedRows(), "anomaly_pct");
assert.equal(scale.min, -100);
assert.equal(scale.max, 100);
assert.notEqual(rain.colorForValue(0, scale, "anomaly_pct"), rain.MISSING_COLOR, "cero medido conserva color de escala");
assert.equal(rain.colorForValue(null, scale, "anomaly_pct"), rain.MISSING_COLOR);
const legend = rain.legendFor("t2-n1");
assert(legend.source.includes("mismo producto"), "la comparabilidad queda explícita en la leyenda");
rain.setRows({ ...payload, nodos: [{ ...payload.nodos[0], baseline_product: "PISCOp-v3.0" }] }, "t2-n1");
assert(rain.legendFor("t2-n1").source.includes("no calibrada"), "producto mixto queda explícito");

const summary = rain.alertsSummary(payload);
assert.equal(summary.nodesInAlert, 1);
assert.equal(summary.populationInAlert, 1200);

(async () => {
  const urls = [];
  const api = async (url) => { urls.push(url); return { fecha: "2026-11-10", nodos: [], resumen: {} }; };
  rain.setEnabled(true);
  rain.setDate("latest");
  rain.setParent("");
  await rain.fetchBatch("t2-n1", api);
  assert.equal(urls.length, 1, "la carga de lluvia es batch (una petición por nivel y fecha)");
  assert(urls[0].includes("nivel=t2-n1") && urls[0].includes("fecha=latest"));
  assert(!urls[0].includes("ids="), "no se genera una petición por feature");
  await rain.fetchBatch("t2-n2", api);
  assert.equal(urls.length, 1, "N2 sin ancestro no consulta los ~50 mil nodos");
  assert(rain.state.message.includes("N1"));
  rain.setParent("AMAZONAS_1");
  await rain.fetchBatch("t2-n2", api);
  assert.equal(urls.length, 2);
  assert(urls[1].includes("nivel=t2-n2") && urls[1].includes("ancestro=AMAZONAS_1"));
  console.log("OK: monitor de lluvia T2 (join FORMA, ventanas, cero/NULL, clases, N2 por ancestro, una petición batch)");
})().catch((error) => { console.error(error); process.exit(1); });
