package app.lrvdlinden.pasr.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.outlined.Payments
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LargeTopAppBar
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.rememberTopAppBarState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import app.lrvdlinden.pasr.data.Card
import app.lrvdlinden.pasr.data.CardEvent
import app.lrvdlinden.pasr.data.CardStore
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** Eén betaling: de kaart en de regel uit Laatst gebruikt. */
private data class PaymentRef(val card: Card, val event: CardEvent)

private val payNl = Locale("nl", "NL")
private val payZone get() = ZoneId.systemDefault()
private fun payDay(ms: Long): LocalDate = Instant.ofEpochMilli(ms).atZone(payZone).toLocalDate()
private fun payFmt(pattern: String, ms: Long) = DateTimeFormatter.ofPattern(pattern, payNl).format(Instant.ofEpochMilli(ms).atZone(payZone))
private fun payCap(s: String) = s.replaceFirstChar { it.titlecase(payNl) }

private fun dayTitle(ms: Long): String {
    val today = LocalDate.now(payZone)
    val d = payDay(ms)
    return when {
        d == today -> "Vandaag"
        d == today.minusDays(1) -> "Gisteren"
        d.year == today.year -> payCap(payFmt("EEEE d MMMM", ms))
        else -> payCap(payFmt("EEEE d MMMM yyyy", ms))
    }
}

/** Hoe de betaling erin kwam. */
private fun how(e: CardEvent): String = when {
    e.kind == "spent" -> "Van tegoed afgeboekt"
    e.source == "pay" -> "Via betaalmelding"
    e.source == "ask" -> "Bevestigd na het tonen"
    else -> "Zelf ingevuld"
}

private fun spoken(p: PaymentRef): String = listOfNotNull(
    UseFormat.title(p.event, p.card), UseFormat.whenWithTime(p.event.date), how(p.event),
    p.event.amount?.let { euro(it, p.card.currencyCode) },
).joinToString(", ")

/**
 * Instellingen › Laatst gebruikt › Betalingen (sinds 1.0.7): alle betalingen van al je kaarten in één lijst, per dag, met
 * de winkel, het bedrag en hoe de betaling erin kwam. Bovenaan staat de regel die je het laatst gebruikte. Leest alleen
 * wat er al in Laatst gebruikt staat, dus bestaande betalingen staan er meteen in.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PaymentsScreen() {
    val nav = LocalNav.current
    val cards by CardStore.cards.collectAsState()
    val scroll = TopAppBarDefaults.exitUntilCollapsedScrollBehavior(rememberTopAppBarState())
    var editing by remember { mutableStateOf<Pair<String, String>?>(null) }   // kaart-id, regel-id

    val active = cards.filter { it.deletedAt == null }
    val payments = active.flatMap { c ->
        val linked = c.history.mapNotNull { it.spentID }.toSet()
        c.history.filter { (it.amount ?: 0.0) > 0.0 && (it.kind == "shown" || (it.kind == "spent" && it.id !in linked)) }
            .map { PaymentRef(c, it) }
    }.sortedByDescending { it.event.date }
    val last = active.mapNotNull { c -> c.uses.firstOrNull()?.let { PaymentRef(c, it) } }.maxByOrNull { it.event.date }
    val days = payments.groupBy { payDay(it.event.date) }.toList().sortedByDescending { it.first }

    Scaffold(
        modifier = Modifier.nestedScroll(scroll.nestedScrollConnection),
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            LargeTopAppBar(
                title = { Text("Betalingen", fontWeight = FontWeight.ExtraBold) },
                navigationIcon = { IconButton({ nav.pop() }) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Terug") } },
                colors = TopAppBarDefaults.largeTopAppBarColors(containerColor = MaterialTheme.colorScheme.background,
                    scrolledContainerColor = MaterialTheme.colorScheme.background),
                scrollBehavior = scroll,
            )
        },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp)) {
            if (last != null) {
                PaymentsHeader("Laatst gebruikt")
                UsesPanel { PaymentRow(last, withDay = true) { if (last.event.kind == "shown") editing = last.card.id to last.event.id } }
            }
            if (payments.isEmpty()) {
                Column(Modifier.fillMaxWidth().padding(vertical = 40.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Icon(Icons.Outlined.Payments, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    Gap(10.dp)
                    Text("Nog geen betalingen", fontWeight = FontWeight.Bold)
                    Text("Vul bij Laatst gebruikt in wat je uitgaf, of leg aankopen vanzelf vast met betaalmeldingen. Dan staan ze hier, per dag.",
                        color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center, style = MaterialTheme.typography.bodySmall)
                }
            }
            days.forEach { (day, list) ->
                val totals = list.groupBy { it.card.currencyCode }.map { (code, l) -> euro(l.sumOf { it.event.amount ?: 0.0 }, code) }.joinToString(" + ")
                Row(Modifier.fillMaxWidth().padding(top = 20.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(dayTitle(list.first().event.date).uppercase(), style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.Bold,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.weight(1f).padding(start = 4.dp).semantics { heading(); contentDescription = dayTitle(list.first().event.date) })
                    Text(totals, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                UsesPanel {
                    list.forEachIndexed { i, p ->
                        PaymentRow(p, withDay = false) { if (p.event.kind == "shown") editing = p.card.id to p.event.id }
                        if (i < list.size - 1) HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    }
                }
            }
            if (payments.isNotEmpty()) {
                Gap(16.dp)
                Text("Je ziet hier de bedragen uit Laatst gebruikt van de laatste 90 dagen, van al je kaarten. Tik op een regel om het bedrag aan te passen.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 4.dp))
            }
            Gap(40.dp)
        }
    }
    editing?.let { (cardId, useId) ->
        val card = cards.firstOrNull { it.id == cardId }
        if (card != null) UseAmountDialog(card, useId, allowsDelete = true, offersReceipt = true) { editing = null } else editing = null
    }
}

@Composable
private fun PaymentsHeader(text: String) {
    Text(text.uppercase(), style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.Bold,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(start = 4.dp, top = 8.dp, bottom = 6.dp).semantics { heading(); contentDescription = text })
}

@Composable
private fun PaymentRow(p: PaymentRef, withDay: Boolean, onTap: () -> Unit) {
    val e = p.event
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(onClick = onTap).padding(vertical = 12.dp)
            .clearAndSetSemantics {
                contentDescription = spoken(p)
                role = Role.Button
                onClick(label = "bedrag aanpassen") { onTap(); true }
            },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        UseLogoTile(p.card)
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(UseFormat.title(e, p.card), fontWeight = FontWeight.Bold)
            val whenText = if (withDay) UseFormat.whenWithTime(e.date) else payFmt("HH:mm", e.date)
            Text("$whenText · ${how(e)}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        val amount = e.amount
        if (amount != null && amount > 0.0) {
            Text(euro(amount, p.card.currencyCode), style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold)
        } else {
            Text("geen bedrag", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
