import AppKit
import Charts
import SwiftUI

struct Point: Decodable {
    let every: Int
    let late: Double
    let median: Double
    let low: Double
    let high: Double
}

struct Sweep: Decodable {
    let native: [Point]
    let redis: [Point]
}

struct GrowthSweep: Decodable {
    let server: [String: [Point]]
    let redis: [String: [Point]]
    let trials: Int
    let traces: Int
}

let ink = Color(red: 0.13, green: 0.19, blue: 0.27)
let secondary = Color(red: 0.28, green: 0.34, blue: 0.42)
let blue = Color(red: 0.17, green: 0.41, blue: 0.65)
let green = Color(red: 0.00, green: 0.48, blue: 0.41)

struct Curve {
    let name: String
    let points: [Point]
    let color: Color
    var dashed = false

    var lineStyle: StrokeStyle { StrokeStyle(lineWidth: 2, dash: dashed ? [4, 3] : []) }
}

struct Column {
    let title: String
    let curves: [Curve]
}

struct Panel: View {
    let curves: [Curve]
    let showRates: Bool

    var body: some View {
        Chart {
            ForEach(curves, id: \.name) { curve in
                ForEach(curve.points, id: \.late) { point in
                    AreaMark(x: .value("Late", point.late), yStart: .value("First quartile", point.low),
                             yEnd: .value("Third quartile", point.high), series: .value("Layout", curve.name))
                        .foregroundStyle(curve.color.opacity(0.15))
                }
            }
            RuleMark(y: .value("Equal performance", 0.0))
                .foregroundStyle(secondary)
                .lineStyle(StrokeStyle(lineWidth: 1, dash: [4, 3]))
            ForEach(curves, id: \.name) { curve in
                ForEach(curve.points, id: \.late) { point in
                    LineMark(x: .value("Late", point.late), y: .value("Throughput gain", point.median),
                             series: .value("Layout", curve.name))
                        .lineStyle(curve.lineStyle)
                        .foregroundStyle(curve.color)
                    PointMark(x: .value("Late", point.late), y: .value("Throughput gain", point.median))
                        .foregroundStyle(curve.color)
                        .symbolSize(18)
                }
            }
        }
        .chartXScale(domain: -4.0...108.0)
        .chartXAxis {
            if showRates {
                AxisMarks(values: [0.0, 10.0, 25.0, 50.0, 75.0, 100.0]) { value in
                    AxisValueLabel(centered: false, anchor: .top, collisionResolution: .disabled) {
                        if let number = value.as(Double.self) {
                            Text("\(Int(number))%").font(.system(size: 10)).foregroundStyle(secondary)
                        }
                    }
                }
            }
        }
        .chartYAxis {
            AxisMarks(position: .leading, values: .automatic(desiredCount: 4)) { value in
                AxisGridLine().foregroundStyle(secondary.opacity(0.21))
                AxisValueLabel {
                    if let number = value.as(Double.self) {
                        Text(number.formatted(.number.precision(.fractionLength(0...1))) + "%")
                            .font(.system(size: 10)).foregroundStyle(secondary)
                    }
                }
            }
        }
        .frame(width: 405, height: 141)
    }
}

struct Figure: View {
    let subtitle: String
    let columns: [Column]
    let trialNote: String
    var showLegend = false
    let workloads = [(0, "Writes only"), (10, "One short range read\nper 10 writes"),
                     (1, "One wider range read\nper write")]

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 5) {
                Text("When does rotation pay off?").font(.system(size: 31, weight: .bold))
                Text(subtitle).font(.system(size: 15)).foregroundStyle(secondary)
            }
            .padding(.bottom, showLegend ? 0 : 12)

            if showLegend {
                HStack(spacing: 20) {
                    ForEach(columns[0].curves, id: \.name) { curve in
                        HStack(spacing: 7) {
                            Path { path in
                                path.move(to: CGPoint(x: 0, y: 2))
                                path.addLine(to: CGPoint(x: 25, y: 2))
                            }
                            .stroke(curve.color, style: curve.lineStyle)
                            .frame(width: 25, height: 4)
                            Text(curve.name).font(.system(size: 12)).foregroundStyle(secondary)
                        }
                    }
                }
                .padding(.bottom, 7)
            }

            Grid(alignment: .leading, horizontalSpacing: 26, verticalSpacing: 11) {
                GridRow {
                    Color.clear.frame(width: 150, height: 1)
                    ForEach(columns, id: \.title) { column in
                        Text(column.title).padding(.leading, 40)
                    }
                }
                .font(.system(size: 16, weight: .bold))
                ForEach(workloads, id: \.0) { every, label in
                    GridRow {
                        Text(label).font(.system(size: 13, weight: .semibold))
                        ForEach(columns, id: \.title) { column in
                            let curves = column.curves.map {
                                Curve(name: $0.name, points: $0.points.filter { $0.every == every },
                                      color: $0.color, dashed: $0.dashed)
                            }
                            Panel(curves: curves, showRates: every == 1)
                        }
                    }
                }
            }

            Text("Share of writes that arrive late").font(.system(size: 13, weight: .medium))
                .frame(maxWidth: .infinity).padding(.leading, 160)
            VStack(alignment: .leading, spacing: 4) {
                Text("Above 0% favors rotation. Dots show the median of paired runs. Shading shows the middle 50%.")
                Text(trialNote)
            }
            .font(.system(size: 11)).foregroundStyle(secondary)
        }
        .foregroundStyle(ink)
        .padding(32)
        .frame(width: 1092, height: showLegend ? 730 : 710, alignment: .topLeading)
        .background(.white)
        .environment(\.colorScheme, .light)
    }
}

func growthCurves(_ points: [String: [Point]]) -> [Curve] {
    [Curve(name: "Original rotation", points: points["original", default: []], color: secondary, dashed: true),
     Curve(name: "Rotation with batched growth", points: points["batched", default: []], color: green)]
}

let args = Array(CommandLine.arguments.dropFirst())
let growth = args.count == 2 && args[1] == "--growth"
guard args.count == 1 || growth else {
    fatalError("Pass the results directory, optionally followed by --growth, and pipe in the chart data")
}

let output = URL(fileURLWithPath: args[0], isDirectory: true)
let input = FileHandle.standardInput.readDataToEndOfFile()
let fileName = growth ? "late-arrival-crossover-batched" : "late-arrival-crossover"

try MainActor.assumeIsolated {
    let figure: Figure
    if growth {
        let data = try JSONDecoder().decode(GrowthSweep.self, from: input)
        figure = Figure(subtitle: "Multi-chunk Redis Time Series · 64 KiB uncompressed · Gain over a packed array with binary search",
                        columns: [Column(title: "From server execution time", curves: growthCurves(data.server)),
                                  Column(title: "End-to-end command throughput", curves: growthCurves(data.redis))],
                        trialNote: "\(data.trials) Redis trials per point across \(data.traces) traces. Each panel uses its own vertical scale.",
                        showLegend: true)
    } else {
        let data = try JSONDecoder().decode(Sweep.self, from: input)
        figure = Figure(subtitle: "64 KiB uncompressed chunks · Throughput gain over a packed array with binary search",
                        columns: [Column(title: "Chunk operations", curves: [Curve(name: "Chunk", points: data.native, color: blue)]),
                                  Column(title: "Full Redis commands", curves: [Curve(name: "Redis", points: data.redis, color: green)])],
                        trialNote: "Seven C++ trials and six Redis trials per point. Each panel uses its own vertical scale.")
    }
    let renderer = ImageRenderer(content: figure)
    renderer.scale = 2
    guard let image = renderer.cgImage,
          let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]) else {
        fatalError("Could not render PNG")
    }
    try png.write(to: output.appendingPathComponent("\(fileName).png"))
    renderer.render { size, draw in
        var bounds = CGRect(origin: .zero, size: size)
        let pdf = output.appendingPathComponent("\(fileName).pdf")
        guard let context = CGContext(pdf as CFURL, mediaBox: &bounds, nil) else {
            fatalError("Could not create PDF")
        }
        context.beginPDFPage(nil)
        draw(context)
        context.endPDFPage()
        context.closePDF()
    }
}
