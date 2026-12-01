// How the 3D model's surfaces take the light: the sky it reflects, and which of a metal scheme's fuselage is metal.
// Shared by the viewer (view3d.ts) and apps that build the model in their own scene (Skyarium's card turntable).

import * as THREE from 'three';
import { colorOf } from '../../../../renderer/dist/index.js';
import type { Livery, LogoPainter } from '../../../../renderer/dist/index.js';

/** Whether a scheme's fuselage shows metal: polished aluminum or a metallic paint (docs/COORDINATES.md, Finish). */
export const isMetal = (scheme: Livery): boolean => scheme.finish === 'bareMetal' || scheme.finish === 'metallic';

/** A metalness-roughness map's colors (blue metalness, green roughness) for paint and for each kind of metal. */
const PAINT_FINISH = '#00731f'; // roughness 0.45, metalness 0.12: the model's paint
const FINISH = { bareMetal: '#0020ff', metallic: '#0052a0' } as const; // roughness 0.13 and 0.32; metalness 1 and 0.63

/**
 * How shiny each part of a metal scheme's fuselage is: the scheme with its base, the metal, in one color and every
 * other paint in another. Drawn with `renderTexture(finishMask(scheme), 'fuselage')` and read as data (not sRGB), it's
 * a three.js metalness-roughness map. Polished aluminum (`bareMetal`) is a mirror, softened; a `metallic` paint is
 * less so. Paint over it is ordinary gloss paint.
 */
export function finishMask(scheme: Livery): Livery {
  const kind = scheme.finish === 'metallic' ? 'metallic' : 'bareMetal';
  const baseName = scheme.fuselage?.base;
  const baseHex = colorOf(scheme, baseName, '').toLowerCase();
  const isBase = (hex: string): boolean => !!baseHex && hex.toLowerCase() === baseHex;
  const walk = (value: unknown, key = ''): unknown => {
    if (typeof value === 'string') {
      return /^#[0-9a-f]{3,8}$/i.test(value) ? (isBase(value) ? FINISH[kind] : PAINT_FINISH) : value;
    }
    if (Array.isArray(value)) return value.map((item) => walk(item));
    if (value && typeof value === 'object') {
      if (key === 'palette') {
        return Object.fromEntries(
          Object.entries(value as Record<string, { hex: string }>).map(([name, entry]) => [
            name,
            { ...entry, hex: name === baseName || isBase(entry.hex) ? FINISH[kind] : PAINT_FINISH },
          ]),
        );
      }
      return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, walk(v, k)]));
    }
    return value;
  };
  return walk(scheme) as Livery;
}

/**
 * The logos for a finish mask: each drawn by `painter` (the page's own, if it has one) with every color made paint,
 * since a logo on metal is paint. Without a painter, or where it has no mark, nothing: never the renderer's
 * placeholder box, which would show as a line of paint on the metal.
 */
export function finishPainter(painter?: LogoPainter): LogoPainter {
  return (logo, box, view) =>
    (painter?.(logo, box, view) ?? '')
      .replace(/#[0-9a-f]{3,8}\b/gi, PAINT_FINISH)
      .replace(/url\(#[^)]*\)/g, PAINT_FINISH);
}

/**
 * The scene's surroundings for reflections: a clear sky, brightest at the horizon, a hazy ground below, and the sun.
 * Polished metal mirrors it (the bright upper side, the dark line of the horizon, the dull belly) and paint takes a
 * little of its light.
 */
export function skyEnvironment(renderer: THREE.WebGLRenderer, sun: THREE.Vector3): THREE.Texture {
  const scene = new THREE.Scene();
  const material = new THREE.ShaderMaterial({
    side: THREE.BackSide,
    uniforms: { sun: { value: sun.clone().normalize() } },
    vertexShader: `varying vec3 direction;
      void main() { direction = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
    fragmentShader: `uniform vec3 sun; varying vec3 direction;
      void main() {
        vec3 d = normalize(direction);
        vec3 zenith = vec3(0.20, 0.36, 0.72), horizon = vec3(0.86, 0.91, 0.97);
        vec3 haze = vec3(0.50, 0.50, 0.48), ground = vec3(0.17, 0.17, 0.16);
        vec3 sky = mix(horizon, zenith, pow(max(d.y, 0.0), 0.5));
        vec3 below = mix(haze, ground, pow(max(-d.y, 0.0), 0.35));
        vec3 color = d.y > 0.0 ? sky : below;
        color += vec3(1.0, 0.97, 0.9) * 40.0 * pow(max(dot(d, sun), 0.0), 900.0);
        gl_FragColor = vec4(color, 1.0);
      }`,
  });
  scene.add(new THREE.Mesh(new THREE.SphereGeometry(10, 64, 32), material));
  const generator = new THREE.PMREMGenerator(renderer);
  const texture = generator.fromScene(scene, 0.01).texture;
  generator.dispose();
  material.dispose();
  return texture;
}
