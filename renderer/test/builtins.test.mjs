// The built-in shapes are the measured types they stand for (tools/builtin-shapes.mjs): their copies in the renderer
// match shapes/ (`npm run build` refreshes them), and a scheme's paint for that type applies on them.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { BUILT_IN, forDrawing } from '../../tools/builtin-shapes.mjs';
import { renderSide, schemeOn, SHAPES } from '../dist/index.js';

const root = new URL('../../', import.meta.url);
const read = (path) => JSON.parse(readFileSync(new URL(path, root)));

test('each built-in shape is its measured type, as in shapes/', () => {
  assert.deepEqual(Object.keys(BUILT_IN).sort(), Object.keys(SHAPES).sort());
  for (const [name, id] of Object.entries(BUILT_IN))
    assert.deepEqual(SHAPES[name], forDrawing(read(`shapes/${id}.json`)), `${name}: run npm run build`);
});

test("a scheme's paint for the type applies on the built-in that is that type", () => {
  const scheme = {
    ...read('liveries/BAW/standard.json'),
    types: { A320: { palette: { marker: { hex: '#123456' } }, fuselage: { base: 'marker' } } },
  };
  assert.equal(schemeOn(scheme, SHAPES.narrowbody).fuselage.base, 'marker');
  assert.notEqual(schemeOn(scheme, SHAPES.widebody).fuselage.base, 'marker');
  assert.match(renderSide(scheme, { shape: SHAPES.narrowbody }), /#123456/);
});
