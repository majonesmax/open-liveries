// The words in a photo and where they are, by macOS's own text recognition (Apple's Vision framework: on this
// machine, no model to download, nothing sent anywhere). For the bench (docs/BENCH.md): titles and registrations
// found on the photo instead of boxed by hand.
//
// Usage: swift tools/ocr.swift PHOTO   (tools/bench.py compiles it once to build/bench/ocr and runs that)
// Prints a JSON array: {"text", "confidence", "box": [left, top, right, bottom] in the photo's pixels}.
import AppKit
import Foundation
import Vision

let url = URL(fileURLWithPath: CommandLine.arguments[1])
guard let image = NSImage(contentsOf: url),
  let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil)
else {
  FileHandle.standardError.write("can't open \(url.path)\n".data(using: .utf8)!)
  exit(1)
}
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = false  // titles and registrations aren't dictionary words
try VNImageRequestHandler(cgImage: cg).perform([request])
let w = Double(cg.width), h = Double(cg.height)
var out: [[String: Any]] = []
for o in request.results ?? [] {
  guard let t = o.topCandidates(1).first else { continue }
  let b = o.boundingBox  // normalized, origin bottom left
  // Each character's box too, so a part of the line can be measured alone (a logo read as a letter beside a title).
  var chars: [[Double]] = []
  let s = t.string
  var i = s.startIndex
  while i < s.endIndex {
    let j = s.index(after: i)
    if let cb = try? t.boundingBox(for: i..<j)?.boundingBox {
      chars.append([cb.minX * w, (1 - cb.maxY) * h, cb.maxX * w, (1 - cb.minY) * h])
    } else {
      chars.append([])
    }
    i = j
  }
  out.append([
    "text": s, "confidence": Double(t.confidence),
    "box": [b.minX * w, (1 - b.maxY) * h, b.maxX * w, (1 - b.minY) * h], "chars": chars,
  ])
}
let data = try JSONSerialization.data(withJSONObject: out)
print(String(data: data, encoding: .utf8)!)
