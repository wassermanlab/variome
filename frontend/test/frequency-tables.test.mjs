import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createTheme, ThemeProvider } from "@mui/material";
import { createServer } from "vite";

let server;
let PopFrequencies;
let MitochondrialFrequencies;
let getGnomadFrequencies;
const theme = createTheme({ palette: { highlight: { main: "#abcdef" } } });

before(async () => {
  server = await createServer({
    server: { middlewareMode: true },
    appType: "custom",
    optimizeDeps: { noDiscovery: true, include: [] },
  });
  PopFrequencies = (await server.ssrLoadModule("/src/components/PopFrequencies.jsx")).default;
  MitochondrialFrequencies = (await server.ssrLoadModule("/src/components/MitochondrialFrequencies.jsx")).default;
  getGnomadFrequencies = (await server.ssrLoadModule("/src/pages/variant.jsx")).getGnomadFrequencies;
});

after(async () => {
  await server?.close();
});

function render(Component, props) {
  return renderToStaticMarkup(
    React.createElement(ThemeProvider, { theme }, React.createElement(Component, {
      pageTitle: "Local",
      ...props,
      bvlFrequencies: {
        ac_tot: null, ac_xx: null, ac_xy: null,
        an_tot: null, an_xx: null, an_xy: null,
        af_tot: null, af_xx: null, af_xy: null,
        hom_tot: null, hom_xx: null, hom_xy: null,
        hemi_tot: null, hemi_xx: null, hemi_xy: null,
        ...props.bvlFrequencies,
      },
    }))
  ).replace(/<style\b[^>]*>[\s\S]*?<\/style>/g, "");
}

test("frequency tables show errors beneath the gnomAD columns", () => {
  for (const [Component, localSpan, gnomadSpan] of [
    [PopFrequencies, 4, 1],
    [MitochondrialFrequencies, 3, 2],
  ]) {
    const html = render(Component, { gnomadFrequencies: { error: "gnomAD connection error" } });
    const rows = [...html.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)];
    const lastRow = rows.at(-1)[1];
    assert.match(lastRow, new RegExp(`colSpan="${localSpan}"[\\s\\S]*colSpan="${gnomadSpan}"`));
    assert.match(lastRow, /role="alert"[^>]*>[\s\S]*gnomAD connection error/);
    assert.equal((html.match(/gnomAD connection error/g) || []).length, 1);
    assert.doesNotMatch(render(Component, { gnomadFrequencies: {} }), /role="alert"/);
  }
});

test("nuclear loading spans all rows including hemizygotes", () => {
  const html = render(PopFrequencies, {
    variantMetadata: { chr: "X" },
    gnomadLoading: true,
  });
  assert.match(html, /rowSpan="5"[^>]*>[\s\S]*Loading gnomAD frequencies/);
  assert.match(html, /No\. of Hemizygotes/);
});

test("missing gnomAD variants show a warning instead of a connection error", () => {
  for (const [Component, field, request] of [
    [PopFrequencies, "variant", undefined],
    [MitochondrialFrequencies, "mitochondrial_variant", {}],
  ]) {
    const response = { errors: [{ message: "Variant not found" }], data: { [field]: null } };
    const frequencies = getGnomadFrequencies(response, request);
    const html = render(Component, { gnomadFrequencies: frequencies });
    const lastRow = [...html.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)].at(-1)[1];
    assert.match(lastRow, /MuiAlert-standardWarning/);
    assert.match(lastRow, /Variant is not in gnomAD/);
    assert.doesNotMatch(html, /gnomAD connection error/);
  }
  assert.equal(getGnomadFrequencies({ data: { variant: null } }).warning, "Variant is not in gnomAD");
  assert.equal(getGnomadFrequencies({ data: { variant: { joint: { ac: 1, an: 2 } } } }).af_tot, 0.5);
  assert.throws(() => getGnomadFrequencies({ errors: [{ message: "Service unavailable" }] }), /Service unavailable/);
});
