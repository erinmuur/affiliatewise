// PDF text on stdout, for piping straight into payment_replies.py.
//
// Built and used so that an invoice's bank details can reach the database
// without passing through a model's context: the text goes down a pipe, and
// only `record`'s masked preview is ever printed.
//
// Vision is used for a page PDFKit finds no text on (a scanned invoice).
//
//   swiftc -O -o tools/pdf_text tools/pdf_text.swift
//   ./tools/pdf_text invoice.pdf | ./venv/bin/python tools/payment_replies.py record ...

import Foundation
import PDFKit
import Vision

let args = CommandLine.arguments
guard args.count > 1 else {
    FileHandle.standardError.write("usage: pdf_text <file.pdf>\n".data(using: .utf8)!)
    exit(2)
}

guard let doc = PDFDocument(url: URL(fileURLWithPath: args[1])) else {
    FileHandle.standardError.write("cannot open PDF\n".data(using: .utf8)!)
    exit(1)
}

func ocr(_ page: PDFPage) -> String {
    let rect = page.bounds(for: .mediaBox)
    let scale: CGFloat = 2
    let size = CGSize(width: rect.width * scale, height: rect.height * scale)
    let image = NSImage(size: size, flipped: false) { box in
        guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
        ctx.setFillColor(.white)
        ctx.fill(box)
        ctx.scaleBy(x: scale, y: scale)
        page.draw(with: .mediaBox, to: ctx)
        return true
    }
    guard let tiff = image.tiffRepresentation,
          let bitmap = NSBitmapImageRep(data: tiff),
          let cg = bitmap.cgImage else { return "" }

    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    try? VNImageRequestHandler(cgImage: cg, options: [:]).perform([request])
    let lines = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    return lines.joined(separator: "\n")
}

var out: [String] = []
for i in 0..<doc.pageCount {
    guard let page = doc.page(at: i) else { continue }
    let text = page.string ?? ""
    out.append(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
               ? ocr(page) : text)
}
print(out.joined(separator: "\n"))
