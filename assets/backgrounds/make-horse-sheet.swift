import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
// make-horse-sheet.swift <sheet.png> <frames> <out.png>
// Cuts each frame of a white-background sprite sheet out of its background (flood fill from the frame edges,
// soft edge by lightness) and places it in a 400x250 cell where the old horses stand: nose at x 383, helmet at y 8.
let a = CommandLine.arguments, n = Int(a[2])!
let img = CGImageSourceCreateImageAtIndex(CGImageSourceCreateWithURL(URL(fileURLWithPath: a[1]) as CFURL, nil)!, 0, nil)!
let W = img.width, H = img.height, fwD = Double(W) / Double(n), fw = Int(fwD)
var px = [UInt8](repeating: 0, count: W*H*4)
let c = CGContext(data: &px, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
c.draw(img, in: CGRect(x: 0, y: 0, width: W, height: H))
func mn(_ i: Int) -> Int { min(Int(px[i]), Int(px[i+1]), Int(px[i+2])) }
func spread(_ i: Int) -> Int { max(Int(px[i]), Int(px[i+1]), Int(px[i+2])) - mn(i) }
var bg = [Bool](repeating: false, count: W*H)
for f in 0..<n {
  let x0 = Int(Double(f)*fwD), x1 = min(W, x0 + fw)
  var stack: [Int] = []
  for x in x0..<x1 { stack.append(x); stack.append((H-1)*W + x) }
  for y in 0..<H { stack.append(y*W + x0); stack.append(y*W + x1 - 1) }
  while let p = stack.popLast() {
    if bg[p] { continue }
    // below the belly only legs and the picture's faint ground shadow are there, so the shadow can go too
    // in front of the jockey's hands the painter left a faint grey haze (243-249) round the head: that is background too
    let front = (Double(p % W).truncatingRemainder(dividingBy: fwD) / fwD) > 0.70 && (p / W) > Int(Double(H)*0.30)
    let i = p*4; if mn(i) < ((p / W) > Int(Double(H)*0.58) ? 222 : front ? 238 : 247) || spread(i) > 12 { continue }
    bg[p] = true; let x = p % W, y = p / W
    if x > x0 { stack.append(p-1) }; if x < x1-1 { stack.append(p+1) }
    if y > 0 { stack.append(p-W) }; if y < H-1 { stack.append(p+W) }
  }
}
// light gaps closed in by the legs (frames where the legs gather under the belly) are background too
do {
  var seen = [Bool](repeating: false, count: W*H)
  for start in (Int(Double(H)*0.58)*W)..<(W*H) where !bg[start] && !seen[start] && mn(start*4) >= 222 && spread(start*4) <= 12 {
    var comp: [Int] = [], stack = [start]; seen[start] = true
    while let p = stack.popLast() {
      comp.append(p); let x = p % W, y = p / W
      for q in [x > 0 ? p-1 : -1, x < W-1 ? p+1 : -1, y > Int(Double(H)*0.58) ? p-W : -1, y < H-1 ? p+W : -1] where q >= 0 && !seen[q] && !bg[q] && mn(q*4) >= 222 && spread(q*4) <= 12 { seen[q] = true; stack.append(q) }
    }
    if comp.count >= 60 { for p in comp { bg[p] = true } }
  }
}
// background closed in between the reins, the head and the neck (and the jockey's arms) is background too:
// near-pure white pockets in the front part of each frame, above the belly
do {
  var seen = [Bool](repeating: false, count: W*H)
  let top = Int(Double(H)*0.62)
  for start in 0..<(top*W) where !bg[start] && !seen[start] && mn(start*4) >= 236 && spread(start*4) <= 9 {
    var comp: [Int] = [], stack = [start]; seen[start] = true
    while let p = stack.popLast() {
      comp.append(p); let x = p % W, y = p / W
      for q in [x > 0 ? p-1 : -1, x < W-1 ? p+1 : -1, y > 0 ? p-W : -1, y < top-1 ? p+W : -1] where q >= 0 && !seen[q] && !bg[q] && mn(q*4) >= 236 && spread(q*4) <= 9 { seen[q] = true; stack.append(q) }
    }
    let lx = Double(comp[0] % W).truncatingRemainder(dividingBy: fwD) / fwD
    if comp.count >= 5 && comp.count <= 220 && lx > 0.70 && (comp[0] / W) > Int(Double(H)*0.30) { for p in comp { bg[p] = true } }
  }
}
// stray bits (a nose tip poking in from the neighbouring frame) are small pieces apart from the horse: drop them
for f in 0..<n {
  let x0 = Int(Double(f)*fwD), x1 = min(W, x0 + fw)
  var seen = [Bool](repeating: false, count: W*H)
  for y in 0..<H { for x in x0..<x1 {
    let start = y*W + x; if bg[start] || seen[start] { continue }
    var comp: [Int] = [], stack = [start]; seen[start] = true
    while let p = stack.popLast() { comp.append(p); let px = p % W, py = p / W
      for q in [px > x0 ? p-1 : -1, px < x1-1 ? p+1 : -1, py > 0 ? p-W : -1, py < H-1 ? p+W : -1] where q >= 0 && !seen[q] && !bg[q] { seen[q] = true; stack.append(q) } }
    if comp.count < 500 { for p in comp { bg[p] = true } }
  } }
}
// faint speed streaks the painter left in front of the jockey: light lines at most 2 pixels tall with background
// just above and below them are background as well (a rein is dark; a coat edge has horse on one side)
for _ in 0..<2 {
  var drop: [Int] = []
  for y in 2..<Int(Double(H)*0.62) { for x in 0..<W where !bg[y*W+x] && mn((y*W+x)*4) >= 160 {
    if (Double(x).truncatingRemainder(dividingBy: fwD) / fwD) <= 0.70 { continue }
    let up = bg[(y-1)*W+x] || bg[(y-2)*W+x], down = y+2 < H && (bg[(y+1)*W+x] || bg[(y+2)*W+x])
    let thinUp = bg[(y-1)*W+x] || (bg[(y-2)*W+x] && !bg[(y-1)*W+x] && mn(((y-1)*W+x)*4) >= 160)
    let thinDown = y+2 < H && (bg[(y+1)*W+x] || (bg[(y+2)*W+x] && mn(((y+1)*W+x)*4) >= 160))
    if up && down && thinUp && thinDown { drop.append(y*W+x) }
  } }
  for p in drop { bg[p] = true }
}
// the far rein under the jaw is a thin dark line with a light outline; the outline next to the background
// would show as white dashes, so it goes (the dark line itself stays)
do {
  var drop: [Int] = []
  for y in Int(Double(H)*0.30)..<(Int(Double(H)*0.62)) { for x in 0..<W where !bg[y*W+x] && mn((y*W+x)*4) >= 170 {
    if (Double(x).truncatingRemainder(dividingBy: fwD) / fwD) <= 0.70 { continue }
    let a = bg[(y-1)*W+x], b = bg[(y+1)*W+x], da = mn(((y-1)*W+x)*4) < 140, db = mn(((y+1)*W+x)*4) < 140
    if (a && db) || (b && da) { drop.append(y*W+x) }
  } }
  for p in drop { bg[p] = true }
}
// only pure white floods (so white silks and saddle cloth inside the outline stay solid); then a 2-pixel
// light fringe next to the background is added so the edge fades instead of leaving a white halo
var edge = bg
for _ in 0..<2 {
  var next = edge
  for p in 0..<(W*H) where !edge[p] && mn(p*4) >= 214 {
    let x = p % W, y = p / W
    if (x > 0 && edge[p-1]) || (x < W-1 && edge[p+1]) || (y > 0 && edge[p-W]) || (y < H-1 && edge[p+W]) { next[p] = true }
  }
  edge = next
}
bg = edge
// alpha: background pixels fade out by lightness so the fringe is soft instead of a white halo
var out = [UInt8](repeating: 0, count: W*H*4)
for p in 0..<(W*H) {
  let i = p*4
  var al = 255.0
  // near-white background (faint grey streaks the painter left) is fully clear; only darker fringe stays soft
  if bg[p] {
    // round the head and the reins the fringe is kept narrow, or the light edge of the thin far rein shows as grey dashes
    let headZone = (Double(p % W).truncatingRemainder(dividingBy: fwD) / fwD) > 0.70 && (p / W) > Int(Double(H)*0.30) && (p / W) < Int(Double(H)*0.62)
    al = headZone ? max(0, min(255, Double(196 - mn(i)) * 255 / 40)) : max(0, min(255, Double(238 - mn(i)) * 255 / 24)) }
  // a background-coloured fringe: darken it to the horse's grey instead of white
  let k = al / 255
  for ch in 0..<3 { var v = Double(px[i+ch]); if bg[p] { v = min(v, 205) }; out[i+ch] = UInt8(v * k) }
  out[i+3] = UInt8(al)
}
let src = CGContext(data: &out, width: W, height: H, bitsPerComponent: 8, bytesPerRow: W*4, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!.makeImage()!
// optional arg 7: extra rows above the 400x250 cell (room for a raised whip); the horse stays where it was
let extraTop = a.count > 7 ? Int(a[7])! : 0
let CW = 400, CH = 250 + extraTop, s = 352.0 / 225.0, ox = 383.0 - 230.0*s, oy = 8.0 - 15.0*s
let dst = CGContext(data: nil, width: CW*n, height: CH, bitsPerComponent: 8, bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
dst.interpolationQuality = .high
for f in 0..<n {
  let cell = src.cropping(to: CGRect(x: Int(Double(f)*fwD), y: 0, width: fw, height: H))!
  // optional per-frame placement "scale;ox,oy;ox,oy;..." (arg 6) puts every frame exactly where a reference frame sits
  var sc = s, fx = ox, fy = oy
  if a.count > 6 { let parts = a[6].split(separator: ";"); sc = Double(parts[0])!; let o = parts[f+1].split(separator: ","); fx = Double(o[0])!; fy = Double(o[1])! }
  // CoreGraphics y runs upward: place the cell so its top row lands at fy from the top
  let dw = Double(fw)*sc, dh = Double(H)*sc
  dst.draw(cell, in: CGRect(x: Double(f*CW) + fx, y: Double(CH) - (fy + Double(extraTop)) - dh, width: dw, height: dh))
}
let d = CGImageDestinationCreateWithURL(URL(fileURLWithPath: a[3]) as CFURL, UTType.png.identifier as CFString, 1, nil)!
CGImageDestinationAddImage(d, dst.makeImage()!, nil); CGImageDestinationFinalize(d); print("ok \(CW*n)x\(CH)")
