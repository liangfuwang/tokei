import Foundation

/// Display only. Always format the original instant in each zone separately.
enum PanelClock: String, CaseIterable {
    case system, beijing, losAngeles, dual
    static let defaultMode: PanelClock = .system
    static let defaultsKey = "panelDisplayTimeZone"

    var title: String {
        switch self {
        case .dual: return L("洛杉矶 + 北京")
        case .system: return L("跟随系统")
        case .beijing: return L("北京")
        case .losAngeles: return L("洛杉矶")
        }
    }

    private static let la = TimeZone(identifier: "America/Los_Angeles")!
    private static let bj = TimeZone(identifier: "Asia/Shanghai")!

    private var zones: [TimeZone] {
        switch self {
        case .dual: return [Self.la, Self.bj]
        case .system: return [NSTimeZone.default]
        case .beijing: return [Self.bj]
        case .losAngeles: return [Self.la]
        }
    }

    private func label(_ zone: TimeZone, _ date: Date) -> String {
        if zone == Self.la { return L("洛杉矶") }
        if zone == Self.bj { return L("北京") }
        return zone.abbreviation(for: date) ?? zone.identifier
    }

    var caption: String {
        self == .system ? label(NSTimeZone.default, Date()) : title
    }

    private enum Precision { case day, minute, second }

    private func render(_ date: Date, precision: Precision, includeDay: Bool,
                        separator: String) -> String {
        zones.map { zone in
            var calendar = Calendar(identifier: .gregorian)
            calendar.timeZone = zone
            let c = calendar.dateComponents([.month, .day, .hour, .minute, .second], from: date)
            var fields = self == .dual ? [label(zone, date)] : []
            if includeDay {
                fields.append(String(format: "%02d-%02d", c.month!, c.day!))
            }
            if precision != .day {
                var time = String(format: "%02d:%02d", c.hour!, c.minute!)
                if precision == .second { time += String(format: ":%02d", c.second!) }
                fields.append(time)
            }
            return fields.joined(separator: " ")
        }.joined(separator: separator)
    }

    func stamp(_ epoch: Int?, stacked: Bool = false) -> String {
        guard let epoch else { return "?" }
        return render(Date(timeIntervalSince1970: TimeInterval(epoch)), precision: .minute,
                      includeDay: true, separator: stacked ? "\n" : " / ")
    }

    func resetLabel(_ epoch: Int) -> String {
        self == .dual ? stamp(epoch, stacked: true) : "· " + stamp(epoch)
    }

    func day(_ epoch: Int, stacked: Bool = false) -> String {
        render(Date(timeIntervalSince1970: TimeInterval(epoch)), precision: .day,
               includeDay: true, separator: stacked ? "\n" : " / ")
    }

    /// Single-zone header and sync clocks keep their original time-only format.
    /// In dual mode the dates are shown whenever either city is on a different day.
    func clock(_ date: Date, seconds: Bool = false, stacked: Bool = false, now: Date = Date()) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = NSTimeZone.default
        let today = calendar.dateComponents([.year, .month, .day], from: now)
        let needsDay = self == .dual && zones.contains { zone in
            calendar.timeZone = zone
            return calendar.dateComponents([.year, .month, .day], from: date) != today
        }
        return render(date, precision: seconds ? .second : .minute,
                      includeDay: needsDay, separator: stacked ? "\n" : " / ")
    }
}
