import SwiftUI
import SwiftData

/// Instellingen › Laatst gebruikt › Betalingen (sinds build 68): alle betalingen van al je kaarten in één lijst, per dag,
/// met de winkel, het bedrag en hoe de betaling erin kwam. Bovenaan staat de regel die je het laatst gebruikte.
///
/// De lijst leest alleen wat er al in Laatst gebruikt staat (bedragen die je zelf invulde, bevestigde na het tonen of die
/// via Opdrachten binnenkwamen), dus bestaande betalingen staan er meteen in. Niets verlaat het toestel.
struct PaymentsView: View {
    @Query(filter: #Predicate<Card> { $0.deletedAt == nil }) private var cards: [Card]
    @State private var editing: PaymentRef?

    struct PaymentRef: Identifiable {
        let card: Card
        let event: CardEvent
        var id: UUID { event.id }
    }

    private struct Day: Identifiable {
        let start: Date
        var payments: [PaymentRef]
        var id: Date { start }
        var total: [String: Double] {
            payments.reduce(into: [:]) { $0[$1.card.currencyCode ?? "EUR", default: 0] += $1.event.amount ?? 0 }
        }
    }

    /// Alle regels met een bedrag (nieuwste eerst): getoonde momenten met bedrag en losse uitgaven van een cadeaukaart.
    private var payments: [PaymentRef] {
        var out: [PaymentRef] = []
        for card in cards where !card.isTemporary {
            let history = card.history
            let linked = Set(history.compactMap(\.spentID))
            for e in history where (e.amount ?? 0) > 0 {
                if e.kind == .shown || (e.kind == .spent && !linked.contains(e.id)) {
                    out.append(PaymentRef(card: card, event: e))
                }
            }
        }
        return out.sorted { $0.event.date > $1.event.date }
    }

    /// Het laatste gebruiksmoment van alle kaarten, ook zonder bedrag.
    private var lastUse: PaymentRef? {
        cards.filter { !$0.isTemporary }
            .compactMap { c in c.uses.first.map { PaymentRef(card: c, event: $0) } }
            .max { $0.event.date < $1.event.date }
    }

    private var days: [Day] {
        let cal = Calendar.current
        var out: [Day] = []
        for p in payments {
            let start = cal.startOfDay(for: p.event.date)
            if out.last?.start == start { out[out.count - 1].payments.append(p) } else { out.append(Day(start: start, payments: [p])) }
        }
        return out
    }

    var body: some View {
        let all = payments
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let last = lastUse {
                    VStack(alignment: .leading, spacing: 6) {
                        header("Laatst gebruikt")
                        UsesPanel { row(last, showAmountPlaceholder: true) }
                    }
                }
                if all.isEmpty {
                    ContentUnavailableView {
                        Label("Nog geen betalingen", systemImage: "eurosign.circle")
                    } description: {
                        Text("Vul bij Laatst gebruikt in wat je uitgaf, of leg aankopen vanzelf vast met Apple Pay. Dan staan ze hier, per dag.")
                    }
                    .padding(.top, 20)
                }
                ForEach(days) { day in
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            header(Self.dayTitle(day.start))
                            Spacer()
                            Text(Self.totalText(day.total))
                                .font(.footnote.weight(.semibold).monospacedDigit())
                                .foregroundStyle(.secondary)
                        }
                        UsesPanel {
                            ForEach(Array(day.payments.enumerated()), id: \.element.id) { index, p in
                                Button { if p.event.kind == .shown { editing = p } } label: { row(p, showAmountPlaceholder: false) }
                                    .buttonStyle(.plain)
                                    .accessibilityElement(children: .ignore)
                                    .accessibilityLabel(Text(Self.spoken(p)))
                                    .accessibilityHint(Text("Dubbeltik om het bedrag aan te passen"))
                                    .accessibilityAddTraits(.isButton)
                                if index < day.payments.count - 1 { Divider() }
                            }
                        }
                    }
                }
                if !all.isEmpty {
                    Text("Je ziet hier de bedragen uit Laatst gebruikt van de laatste 90 dagen, van al je kaarten. Tik op een regel om het bedrag aan te passen.")
                        .font(.footnote).foregroundStyle(.secondary)
                        .padding(.horizontal, 4)
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
        }
        .background(Brand.ink.ignoresSafeArea())
        .navigationTitle("Betalingen")
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .sheet(item: $editing) { p in
            UseAmountSheet(card: p.card, useID: p.event.id, allowsDelete: true, offersReceipt: true)
                .presentationDetents([.medium, .large])
        }
    }

    private func header(_ text: String) -> some View {
        Text(text.uppercased(with: UseFormat.locale))
            .font(.footnote.weight(.bold))
            .tracking(0.6)
            .foregroundStyle(.secondary)
            .padding(.horizontal, 4)
            .accessibilityAddTraits(.isHeader)
            .accessibilityLabel(Text(text))
    }

    private func row(_ p: PaymentRef, showAmountPlaceholder: Bool) -> some View {
        HStack(spacing: 12) {
            UseLogoTile(card: p.card)
            VStack(alignment: .leading, spacing: 1) {
                Text(UseFormat.title(p.event, card: p.card))
                    .font(.body.weight(.bold)).foregroundStyle(.primary)
                HStack(spacing: 4) {
                    Text(showAmountPlaceholder ? UseFormat.whenWithTime(p.event.date) : Self.time(p.event.date))
                    Text("·")
                    Text(Self.how(p.event))
                    if p.event.receiptID != nil {
                        Image(systemName: "doc.text.fill").imageScale(.small).accessibilityLabel(Text("met bonnetje"))
                    }
                }
                .font(.footnote).foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .multilineTextAlignment(.leading)
            if let amount = p.event.amount, amount > 0 {
                Text(UseFormat.money(amount, card: p.card))
                    .font(.subheadline.weight(.semibold).monospacedDigit())
            } else if showAmountPlaceholder {
                Text("geen bedrag").font(.footnote).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 12)
        .contentShape(Rectangle())
    }

    // MARK: Teksten

    static func time(_ date: Date) -> String {
        date.formatted(.dateTime.hour(.twoDigits(amPM: .omitted)).minute().locale(UseFormat.locale))
    }

    /// "Vandaag", "Gisteren" of "Maandag 30 november" (met het jaar als het niet dit jaar is).
    static func dayTitle(_ date: Date) -> String {
        let cal = Calendar.current
        if cal.isDateInToday(date) { return String(localized: "Vandaag") }
        if cal.isDateInYesterday(date) { return String(localized: "Gisteren") }
        let sameYear = cal.isDate(date, equalTo: .now, toGranularity: .year)
        let text = sameYear
            ? date.formatted(.dateTime.weekday(.wide).day().month(.wide).locale(UseFormat.locale))
            : date.formatted(.dateTime.weekday(.wide).day().month(.wide).year().locale(UseFormat.locale))
        return text.prefix(1).uppercased() + text.dropFirst()
    }

    /// Hoe de betaling erin kwam.
    static func how(_ e: CardEvent) -> String {
        if e.kind == .spent { return String(localized: "Van tegoed afgeboekt") }
        switch e.source {
        case "pay": return String(localized: "Apple Pay via Opdrachten")
        case "ask": return String(localized: "Bevestigd na het tonen")
        default: return String(localized: "Zelf ingevuld")
        }
    }

    static func totalText(_ totals: [String: Double]) -> String {
        totals.sorted { $0.key < $1.key }
            .map { CardHistoryFormat.money($0.value, $0.key) }
            .joined(separator: " + ")
    }

    static func spoken(_ p: PaymentRef) -> String {
        var parts = [UseFormat.title(p.event, card: p.card), UseFormat.whenWithTime(p.event.date), how(p.event)]
        if let a = p.event.amount { parts.append(UseFormat.money(a, card: p.card)) }
        return parts.joined(separator: ", ")
    }
}
