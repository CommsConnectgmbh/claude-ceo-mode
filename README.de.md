[English](README.md)

# claude-ceo-mode

**Gib Claude Code einen Auftrag. Es arbeitet, bis Belege zeigen, dass er fertig ist, oder sagt dir genau, was fehlt.**

Lange Aufträge enden in Claude Code oft zu früh: mit einer Rückfrage, einem Zwischenbericht, „Tests laufen noch“, einem Absturz oder einem Nutzungslimit. `/ceo` ändert, wer über das Ende entscheidet. Das ist nicht mehr Claude. Das sind Befehle und ein zweites Modell.

- **Gates:** Jedes zugesagte Ergebnis bekommt einen Befehl. Es zählt nur, wenn dieses Werkzeug ihn selbst ausgeführt hat und er mit 0 endete.
- **Unabhängige Prüfung:** Ein anderes Modell prüft Auftrag, Gates, Änderungen und Entscheidungen. Jede spätere Änderung macht das Urteil ungültig, und alle Prüfbefehle müssen auf genau dem geprüften Stand bestanden haben.
- **Stop-Hook:** Hält die Sitzung offen, solange etwas fehlt, und gibt sie sichtbar frei, wenn nichts mehr vorangeht.
- **Wächter (optional):** Setzt Aufträge nach einem Absturz fort, wartet das Ende eines Nutzungslimits ab oder übergibt an Codex oder Gemini.

Nur Python-Standardbibliothek, ab 3.9. MIT-Lizenz.

## Installation

Voraussetzungen: Claude Code, `python3`, macOS oder Linux. Für die Prüfung durch ein anderes Modell: eine angemeldete [Codex CLI](https://github.com/openai/codex) oder [Gemini CLI](https://github.com/google-gemini/gemini-cli). Ohne beide prüft ein frischer Claude-Prozess.

```bash
git clone https://github.com/CommsConnectgmbh/claude-ceo-mode
cd claude-ceo-mode
./install.sh
```

Oder als Plugin. Der volle Befehl heißt dann `/ceo-mode:ceo`, und `/ceo` geht, solange kein anderer Skill so heißt:

```text
/plugin marketplace add CommsConnectgmbh/claude-ceo-mode
/plugin install ceo-mode@claude-ceo-mode
```

Nutze nur einen der beiden Wege, sonst läuft jeder Hook doppelt. `./uninstall.sh` entfernt alles außer deinen Auftragsdaten und der Sicherung der Einstellungen. Deine anderen Hooks bleiben, wie sie sind.

> **Datenschutz:** Standardmäßig schickt die Prüfung Auftrag, Änderungen und Prüfausgaben an Codex oder Gemini. Für Vertrauliches nutze `/ceo --no-handoff <Auftrag>` oder setze `"no_handoff": true` in der [Konfiguration](docs/configuration.md). Dann sieht es nur Claude.

## Benutzung

| Befehl | Wirkung |
| --- | --- |
| `/ceo <Auftrag>` | Claude legt los, entscheidet offene Punkte selbst und hält die Gründe fest |
| `/ceo plan <Auftrag>` | Claude stellt alle Fragen einmal am Anfang und arbeitet danach ohne Rückfragen |
| `/ceo status` | Gates, Prüfung, Entscheidungen |
| `/ceo stop` | Auftrag beenden. Das kannst nur du, nicht Claude |
| `/ceo resume` | Festgefahrenen, gestoppten oder blockierten Auftrag wieder aufnehmen |

`/ceo <mehr>` während eines Auftrags ergänzt ihn. Esc unterbricht Claude wie gewohnt, der Auftrag bleibt aber aktiv. Auch die Bitte an Claude, aufzuhören, beendet ihn nicht. Das macht nur `/ceo stop`.

Ein Auftrag endet auf eine von vier Arten, und nur die erste heißt fertig:

- **done:** alle Gates bestanden, gültige Freigabe durch den Prüfer
- **blocked:** alles andere bestanden, der Rest braucht dich (Zugang, Geld, unumkehrbare Wirkung). Der Bericht nennt, was genau. Hält eine Prüfung die Blockade für lösbar, geht die Arbeit weiter
- **stalled:** kein Fortschritt über mehrere Versuche
- **stopped:** von dir beendet

## So funktioniert es

1. `/ceo` speichert deinen Wortlaut in `~/.claude/ceo`, außerhalb des Projekts und an diese Sitzung gebunden.
2. Claude legt Gates fest, zum Beispiel `--outcome "Import verträgt leere Dateien" --check "pytest tests/test_import.py -k empty"`.
3. Will Claude aufhören, sieht der Hook auf die Gates. Fehlt etwas, bekommt Claude die Liste und arbeitet weiter.
4. `ceo.py review` führt alle Prüfbefehle erneut aus, zweimal, falls einer davon Dateien schreibt, und fragt den Prüfer. Befehle, die bei jedem Lauf Dateien ändern, haben keinen gemeinsamen Stand und werden benannt. Das Urteil ist an einen Hash aus Auftrag, Gates, Entscheidungen und Git-Stand gebunden.
5. Entfernte oder geänderte Gates, manuelle Gates und jede Entscheidung sieht der Prüfer.

**Hintergrundarbeit:** Hört Claude auf, während eine Hintergrundaufgabe läuft, fragt der Hook einmal nach, ob sich das Warten lohnt. Beendet Claude den Zug erneut, darf die Sitzung warten, denn Claude Code weckt sie am Ende der Aufgabe. Nach einer Stunde (`max_background_wait_seconds`) weckt sie stattdessen der Hook, damit ein Server ohne Ende den Auftrag nicht liegen lässt.

**Wächter:** siehe [docs/watcher.md](docs/watcher.md) (englisch). Er startet nie ungefragt.

## Was es nicht kann

- **Berechtigungen umgehen.** Für alles, was Claude selbst tut, gelten Rückfragen, Verbote, deine Hooks und der Git-Schutz weiter. In einer unbeaufsichtigten Sitzung wird abgelehnt, was deine Einstellungen nicht erlauben.
- **Deine Berechtigungsregeln auf Prüfbefehle anwenden.** `ceo.py check`, `ceo.py review` und der Wächter führen die hinterlegten Prüfbefehle direkt aus, mit deinen Benutzerrechten und ohne Sandbox. Wer `check` oder `review` pauschal erlaubt, erlaubt diese Befehle und den Projektcode, den sie aufrufen. Siehe [Berechtigungen](docs/configuration.md#permissions).
- **Geschmack prüfen.** Ob ein Text oder Entwurf gut ist, misst kein Befehl. Manuelle Gates stellen nur sicher, dass ein Prüfer hingesehen hat.
- **Ein unklares Ziel heilen.** „Mach es besser“ führt zu Gates, die etwas anderes messen. Nutze `/ceo plan`.
- **Richtigkeit garantieren.** Die Gates schreibt das Modell, das auch die Arbeit macht, und Prüfer irren sich.
- **Jeden Fortschritt erkennen.** Änderungen außerhalb des Arbeitsordners sind nur über Gates sichtbar. Von Git ignorierte Dateien und Ordner wie `node_modules` oder `.venv` gehören nicht zum Fingerabdruck. Ein Ordner, der sich nicht vollständig erfassen lässt (nicht lesbar oder ohne Git mehr als 300.000 Dateien), gilt nie als fertig.
- **Einen entschlossenen Agenten aufhalten.** Es verhindert Abkürzungen und ist keine Sicherheitsgrenze. Siehe [SECURITY.md](SECURITY.md).
- **Tokens sparen.** Es arbeitet weiter, wo Claude aufgehört hätte, und Prüfungen kosten zusätzlich. Die Grenzen sind einstellbar.
- **Etwas über Gemini versprechen.** Der Aufruf folgt der offiziellen Dokumentation, ist aber nicht live getestet.
- **Den Wächter unter Windows betreiben.** Skill und Hooks kommen dort ohne Sonderwege aus, sind aber ungetestet.

## Verhältnis zu Vorarbeiten

| | Wer entscheidet, dass es fertig ist | Nach Absturz oder Limit |
| --- | --- | --- |
| [`/goal`](https://code.claude.com/docs/en/goal) (eingebaut) | Ein kleines Modell liest das Gespräch. Es führt keine Befehle aus | Bleibt gesetzt, läuft weiter, wenn du die Sitzung fortsetzt |
| [Ralph Loop](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/ralph-loop) | Claude selbst über einen vereinbarten Text, oder eine Höchstzahl an Runden | Nicht abgedeckt |
| [unlazy](https://github.com/Leonxlnx/unlazy) | Gates mit Befehlen in einer Datei im Projekt, Stop-Hook optional | Nicht abgedeckt |
| claude-ceo-mode | Gates mit Befehlen, die dieses Werkzeug ausgeführt hat, plus Prüfung durch ein anderes Modell | Wächter setzt fort, wartet oder übergibt |

`/goal` braucht keine Installation und reicht für viele Aufträge. unlazy deckt Planung und Zerlegung großer Arbeiten deutlich gründlicher ab. Die Idee der Gates mit Befehlen und der Schleifenschutz, der Zustände statt Zeitstempel vergleicht, stammen von unlazy. Der Code hier ist eigenständig geschrieben.

## Tests

```bash
python3 -m unittest discover -s tests
```

Die Tests nutzen einen Wegwerfordner als Home und Attrappen für `claude`, `codex` und `gemini`. Sie brauchen weder Netz noch Konto und sagen deshalb nichts über eine echte Sitzung aus. Dafür gibt es eine [Anleitung für den Abnahmelauf](docs/acceptance.md) (englisch). Schneller mit drei Modulen gleichzeitig: `cd tests && ls test_*.py | xargs -n1 -P3 python3 -m unittest`.

## Lizenz

[MIT](LICENSE), Copyright 2026 [Rainer Roloff](https://rainerroloff.de).
