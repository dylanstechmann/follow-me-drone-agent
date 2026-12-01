// OpenSCAD in the browser and in tools/render_parts.mjs, plus STL measurements
// and browser-side printer-bed fit / overhang checks.
// Uses OpenSCAD's WebAssembly build (2025.01.19) with the Manifold geometry backend,
// which renders these parts in well under a second instead of 10 to 20 seconds.

// OpenSCAD's -D flag for one parameter: numbers and true/false as they are, text quoted.
export function defineFlag(name, value) {
  const text = typeof value === "string" ? JSON.stringify(value) : String(value);
  return ["-D", `${name}=${text}`];
}

// Render one source to a binary STL. A fresh instance per call: one cannot render twice.
export async function renderStl(createOpenSCAD, source, overrides = {}) {
  const messages = [];
  const openscad = await createOpenSCAD({ print: (s) => messages.push(s), printErr: (s) => messages.push(s) });
  const module = openscad.getInstance();
  module.FS.writeFile("/part.scad", source);
  const args = ["/part.scad", "-o", "/part.stl", "--backend=manifold", "--export-format=binstl"];
  for (const [name, value] of Object.entries(overrides)) args.push(...defineFlag(name, value));
  const code = module.callMain(args);
  const problems = messages.filter((m) => /ERROR|WARNING/.test(m));
  if (code !== 0) throw new Error(problems.join(" ") || `OpenSCAD exited with ${code}`);
  return { bytes: module.FS.readFile("/part.stl"), warnings: problems };
}

// Size, triangle count and solid volume (mm^3) of a binary STL.
export function meshStats(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (bytes.byteLength < 84) throw new Error("not a binary STL");
  const triangles = view.getUint32(80, true);
  if (84 + triangles * 50 !== bytes.byteLength) throw new Error("not a binary STL");
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  let volume = 0;
  for (let t = 0; t < triangles; t += 1) {
    const p = [];
    for (let k = 0; k < 9; k += 1) p.push(view.getFloat32(84 + t * 50 + 12 + k * 4, true));
    for (let k = 0; k < 9; k += 1) {
      min[k % 3] = Math.min(min[k % 3], p[k]);
      max[k % 3] = Math.max(max[k % 3], p[k]);
    }
    const [ax, ay, az, bx, by, bz, cx, cy, cz] = p;
    volume += (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6;
  }
  return { triangles, min, max, size: [0, 1, 2].map((d) => max[d] - min[d]), volume: Math.abs(volume) };
}

// Browser-side geometry check matching follow_me.fabrication.analyze_stl:
// bed fit + per-triangle downward overhang classification (> thresholdDeg off vertical, above bed).
export function analyzeMesh(bytes, { bedMm = [220, 220, 250], overhangThresholdDeg = 45, flagAreaMm2 = 1.0 } = {}) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (bytes.byteLength < 84) throw new Error("not a binary STL");
  const triangles = view.getUint32(80, true);
  if (triangles === 0 || 84 + triangles * 50 !== bytes.byteLength) throw new Error("not a binary STL");

  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  const faceArea = new Float64Array(triangles);
  const faceNz = new Float64Array(triangles);
  const faceMaxZ = new Float64Array(triangles);
  let volume = 0;

  for (let t = 0; t < triangles; t += 1) {
    const base = 84 + t * 50 + 12;
    const ax = view.getFloat32(base, true);
    const ay = view.getFloat32(base + 4, true);
    const az = view.getFloat32(base + 8, true);
    const bx = view.getFloat32(base + 12, true);
    const by = view.getFloat32(base + 16, true);
    const bz = view.getFloat32(base + 20, true);
    const cx = view.getFloat32(base + 24, true);
    const cy = view.getFloat32(base + 28, true);
    const cz = view.getFloat32(base + 32, true);

    if (ax < min[0]) min[0] = ax;
    if (bx < min[0]) min[0] = bx;
    if (cx < min[0]) min[0] = cx;
    if (ay < min[1]) min[1] = ay;
    if (by < min[1]) min[1] = by;
    if (cy < min[1]) min[1] = cy;
    if (az < min[2]) min[2] = az;
    if (bz < min[2]) min[2] = bz;
    if (cz < min[2]) min[2] = cz;

    if (ax > max[0]) max[0] = ax;
    if (bx > max[0]) max[0] = bx;
    if (cx > max[0]) max[0] = cx;
    if (ay > max[1]) max[1] = ay;
    if (by > max[1]) max[1] = by;
    if (cy > max[1]) max[1] = cy;
    if (az > max[2]) max[2] = az;
    if (bz > max[2]) max[2] = bz;
    if (cz > max[2]) max[2] = cz;

    volume += (ax * (by * cz - bz * cy) - ay * (bx * cz - bz * cx) + az * (bx * cy - by * cx)) / 6;

    const ux = bx - ax;
    const uy = by - ay;
    const uz = bz - az;
    const vx = cx - ax;
    const vy = cy - ay;
    const vz = cz - az;
    const nx = uy * vz - uz * vy;
    const ny = uz * vx - ux * vz;
    const nz = ux * vy - uy * vx;
    const norm = Math.hypot(nx, ny, nz);
    if (norm > 1e-12) {
      faceArea[t] = 0.5 * norm;
      faceNz[t] = nz / norm;
      faceMaxZ[t] = Math.max(az, bz, cz);
    }
  }

  const size = [max[0] - min[0], max[1] - min[1], max[2] - min[2]];
  const fitsBed = size[0] <= bedMm[0] + 1e-6 && size[1] <= bedMm[1] + 1e-6 && size[2] <= bedMm[2] + 1e-6;
  const bedMarginMm = [bedMm[0] - size[0], bedMm[1] - size[1], bedMm[2] - size[2]];

  const overhangFlags = new Uint8Array(triangles);
  const bedTol = min[2] + 0.05;
  let overhangTriangles = 0;
  let overhangAreaMm2 = 0;
  let nonBedAreaMm2 = 0;
  let maxOverhangAngleDeg = 0;

  for (let t = 0; t < triangles; t += 1) {
    const area = faceArea[t];
    if (area <= 0) continue;
    const nz = faceNz[t];
    if (faceMaxZ[t] <= bedTol && nz < -0.99) continue; // resting on the build plate
    nonBedAreaMm2 += area;
    if (nz < 0) {
      const clamped = Math.min(1, Math.max(0, -nz));
      const angleDeg = (Math.asin(clamped) * 180) / Math.PI;
      if (angleDeg > maxOverhangAngleDeg) maxOverhangAngleDeg = angleDeg;
      if (angleDeg > overhangThresholdDeg + 0.1) {
        overhangFlags[t] = 1;
        overhangTriangles += 1;
        overhangAreaMm2 += area;
      }
    }
  }

  return {
    triangles,
    min,
    max,
    size,
    volume: Math.abs(volume),
    bedMm,
    fitsBed,
    bedMarginMm,
    overhangThresholdDeg,
    overhangFlags,
    overhangTriangles,
    overhangAreaMm2: Math.round(overhangAreaMm2 * 100) / 100,
    overhangSharePct: nonBedAreaMm2 > 0 ? Math.round((10000 * overhangAreaMm2) / nonBedAreaMm2) / 100 : 0,
    maxOverhangAngleDeg: Math.round(maxOverhangAngleDeg * 10) / 10,
    overhangFlagged: overhangAreaMm2 >= flagAreaMm2,
  };
}
