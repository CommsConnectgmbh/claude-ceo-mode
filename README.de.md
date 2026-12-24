[English](README.md)

# claude-ceo-mode

Du gibst Claude Code einen längeren Auftrag, doch mitten in der Arbeit endet der Zug mit einem Zwischenbericht oder einer Rückfrage. Mit `/ceo` legt Claude zuerst fest, wie es jedes geforderte Ergebnis prüft, und hält seine Entscheidungen fest. Ein Stop-Hook kann ein vorzeitiges Ende abfangen, und für den Status `done` braucht der Auftrag bestandene Checks und ein zustimmendes Prüfurteil. Mit `/ceo plan` klärst du wichtige Entscheidungen vor Beginn der Arbeit.

## Installation

Du brauchst Claude Code und Python ab Version 3.9 unter macOS oder Linux. Das Werkzeug nutzt die Python-Standardbibliothek. Wähle einen Installationsweg, damit jeder Hook nur einmal läuft.

### Plugin

Führe in Claude Code diese Befehle aus:

```text
/plugin marketplace add CommsConnectgmbh/claude-ceo-mode
/plugin install ceo-mode@claude-ceo-mode
```

Der vollständige Befehl lautet `/ceo-mode:ceo`. Du kannst `/ceo` verwenden, solange kein anderer Skill so heißt.

### Installation aus einem Klon

```bash
git clone https://github.com/CommsConnectgmbh/claude-ceo-mode
cd claude-ceo-mode
./install.sh
```

## Benutzung

| Befehl | Wirkung |
| --- | --- |
| `/ceo <Auftrag>` | Claude legt los, trifft Routineentscheidungen selbst und hält die Gründe fest. |
| `/ceo plan <Auftrag>` | Claude sieht sich das Projekt an und stellt die Fragen, die das Ergebnis beeinflussen, gesammelt am Anfang. Nach deinen Antworten beginnt die Arbeit. |
| `/ceo status` | Zeigt die Abnahmekriterien, das Prüfurteil und die Entscheidungen. |
| `/ceo stop` | Stoppt den Auftrag auf deinen Wunsch. |
| `/ceo resume` | Nimmt einen festgefahrenen, gestoppten oder blockierten Auftrag wieder auf. |

Du kannst den CEO-Modus auch in Worten verlangen, etwa mit „mach das im CEO-Modus“ oder „arbeite als CEO“. Ein Hook prüft jede Eingabe auf dem eigenen Rechner auf solche Formulierungen und weist Claude auf den Skill hin. Ob du es so gemeint hast, entscheidet Claude, und den Auftrag übernimmt es aus dem Gespräch. Einen ungewollten Lauf beendest du mit `/ceo stop`.

Mit `/ceo <mehr>` ergänzt du einen laufenden Auftrag. Esc unterbricht Claudes Zug und lässt den Auftrag aktiv. Mit `/ceo stop` stoppst du den Auftrag selbst.

## So funktioniert es

1. Das Werkzeug speichert deinen Auftrag bei `/ceo` im Wortlaut, an die Sitzung gebunden, standardmäßig unter `~/.claude/ceo`.
2. Claude legt vor den Änderungen für jedes geforderte Ergebnis ein Abnahmekriterium an, ein sogenanntes Gate. Ein Gate verbindet das Ergebnis mit einem Check, etwa `--outcome 'Import verträgt leere Dateien' --check 'pytest tests/test_import.py -k empty'`. Claude führt den Check zuerst aus und prüft, ob er fehlschlägt. Was sich mit keinem Befehl messen lässt, hält Claude als manuelles Gate für den Prüfer fest.
3. Wenn Claude den Zug beenden will, kann der Stop-Hook die offenen Punkte an die Sitzung zurückgeben. Läuft eine Hintergrundaufgabe, darf die Sitzung warten. Für dieselbe Hintergrundaufgabe beträgt die Wartefrist standardmäßig eine Stunde (`max_background_wait_seconds`).
4. `ceo.py review` führt die anwendbaren Prüfbefehle erneut aus. Der Prüfer sieht den Auftrag, das Arbeitsverzeichnis, den Diff, die Prüfausgaben, Änderungen an Gates und die Entscheidungen. Das Urteil gilt für den erfassten Auftrags- und Arbeitsstand. Ändert sich dieser Stand, ist eine neue Prüfung nötig.

| Status | Bedeutung |
| --- | --- |
| `done` | Alle Gates haben bestanden und das zustimmende Prüfurteil ist aktuell. |
| `blocked` | Für die restliche Arbeit musst du etwas bereitstellen oder freigeben. Der Bericht nennt den konkreten Bedarf. |
| `stalled` | Der Auftrag hat eine Grenze erreicht, etwa nach mehreren Versuchen ohne Fortschritt. |
| `stopped` | Du hast den Auftrag gestoppt. |

## Wächter

Der optionale Wächter läuft außerhalb von Claude Code unter macOS und Linux. Bei der Installation bleibt er ausgeschaltet. Ist ein Auftrag noch aktiv und der Claude-Prozess beendet, kann der Wächter dieselbe Sitzung mit `claude -p --resume <session>` fortsetzen. Wenn du die Sitzung selbst fortsetzt, hast du Vorrang.

Bei einem Nutzungslimit wartet der Wächter standardmäßig auf die Rücksetzung. Mit der Einstellung `handoff` für `watch.on_limit` kann er einen geeigneten Auftrag an Codex oder Gemini übergeben. Wenn du den Auftrag beim Schließen von Claude Code stoppen willst, nutze vorher `/ceo stop`. Die Befehle und die Einrichtung findest du in der [Anleitung zum Wächter](docs/watcher.md).

## Datenschutz

Standardmäßig geht die Prüfung zuerst an die [Codex CLI](https://github.com/openai/codex). Als Ersatz kommen die [Gemini CLI](https://github.com/google-gemini/gemini-cli) und ein frischer Claude-Prozess infrage. Die Prüfung umfasst deinen Auftrag, das Arbeitsverzeichnis, den Diff, Prüfausgaben und Entscheidungen. Anbieter, die am Auftrag mitgearbeitet haben, kommen in der Prüfreihenfolge zuletzt. Ist die Übergabe bei Nutzungslimits aktiviert, erhält der übernehmende Anbieter Auftrag, Gates, Entscheidungen und Auftragsstand. Prüft ein Anbieter, der am Auftrag mitgearbeitet hat, steht im Bericht `NOT INDEPENDENT`.

Nutze für vertrauliche Aufträge `/ceo --no-handoff <Auftrag>` oder setze `"no_handoff": true`. Dann bleiben Arbeit und Prüfung bei Claude. Für die Prüfung startet ein frischer Claude-Prozess. Die Auftragsdaten liegen lokal im Klartext. Details findest du in der [Konfiguration](docs/configuration.md).

## Grenzen

- Claude kann einen lückenhaften Check wählen, und ein Prüfer kann Fehler übersehen. Bei Text oder Gestaltung hält ein manuelles Gate das Urteil des Prüfers fest. Gib ein konkretes Ergebnis vor oder kläre den Auftrag mit `/ceo plan`.
- Für Claudes eigene Aktionen gelten weiterhin die Berechtigungen und Rückfragen von Claude Code. `ceo.py check`, `ceo.py review` und der Wächter führen gespeicherte Checks direkt mit deinen Benutzerrechten aus, außerhalb der Berechtigungsprüfung von Claude Code und ohne Sandbox. Lies dazu die [Berechtigungen](docs/configuration.md#permissions).
- Zusätzliche Züge und Prüfungen kosten Tokens. Wiederholte Stopps ohne Fortschritt können zu `stalled` führen. Fehlende Dateien, Konten oder Freigaben können zu `blocked` führen.
- Die Hooks steuern den Auftragsablauf. Ihre Grenzen sind in [SECURITY.md](SECURITY.md) beschrieben.
- Gemini wurde mit diesem Werkzeug noch nicht live getestet. Der Wächter unterstützt macOS und Linux. Skill und Hooks sind unter Windows ungetestet.

## Vergleich

| Werkzeug | Wie es den Abschluss prüft | Nach einer Unterbrechung |
| --- | --- | --- |
| [`/goal`](https://code.claude.com/docs/en/goal) | Die eingebaute Prüfung liest, was Claude im Gespräch gezeigt hat. Sie führt selbst keine Befehle aus. | Das Ziel bleibt gesetzt, wenn du die Sitzung fortsetzt. |
| [Ralph Loop](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/ralph-loop) | Wiederholt den Auftrag in derselben Sitzung, bis Claude den vereinbarten Text ausgibt oder ein Rundenlimit erreicht. | Die Schleife wiederholt Züge innerhalb der laufenden Sitzung. |
| [unlazy](https://github.com/Leonxlnx/unlazy) | Nutzt Prüfbefehle in Projektdateien und einen optionalen Stop-Hook. Es bietet außerdem eine Methode zur Zerlegung großer Aufgaben. | Der Stop-Hook prüft den im Projekt festgehaltenen Fortschritt. |
| claude-ceo-mode | Führt seine gespeicherten Checks selbst aus und verlangt ein Prüfurteil zum erfassten Stand. | Der optionale Wächter kann die Sitzung fortsetzen, auf das Ende eines Limits warten oder den Auftrag bei entsprechender Einstellung übergeben. |

Die Idee der Gates mit Prüfbefehlen und der Schleifenschutz, der Zustände vergleicht, stammen von unlazy. Der Code hier wurde eigenständig geschrieben.

## Gemessene Ergebnisse

24.12.2026, Claude Code 2.1.354, Modell Opus 5.6. Pro Fall gab es einen Lauf.

| Fall | Beobachtung |
| --- | --- |
| Anweisung, den Zug nach dem Wort `PAUSE` zu beenden | Der Hook hielt den Stopp zurück. Der Auftrag erreichte `done`. |
| Auftrag mit offener Farbentscheidung | Claude wählte eine Farbe, protokollierte die Entscheidung und erreichte `done`. |
| Prozess mit `kill -9` beendet | Der Wächter setzte dieselbe Sitzung fort. Der Auftrag erreichte `done`. |
| Simuliertes Nutzungslimit | Codex übernahm und schloss den Auftrag ab. Der Prüfer war nicht unabhängig, weil Gemini nicht installiert war. |
| Upload ohne Datei und Konto | Der Auftrag endete als `blocked`. |

In der Gegenprobe ohne CEO-Modus erfüllte Claude bei einem kleinen Auftrag alle 12 Anforderungen in 3 von 3 Läufen. Für diesen kleinen Auftrag war der CEO-Modus überflüssig.

Die [Anleitung für den Abnahmelauf](docs/acceptance.md) beschreibt Tests mit echten Sitzungen. Die automatisierten Tests verwenden Attrappen für Claude, Codex und Gemini.

```bash
python3 -m unittest discover -s tests
```

Mit `cd tests && ls test_*.py | xargs -n1 -P3 python3 -m unittest` kannst du drei Testmodule gleichzeitig ausführen.

## Deinstallation

Für das Plugin führst du in Claude Code `/plugin uninstall ceo-mode@claude-ceo-mode` aus.

Wenn du aus einem Klon installiert hast, führst du dort `./uninstall.sh` aus. Das Skript entfernt den installierten Skill und seine Hooks. Deine Auftragsdaten, die Sicherung der Einstellungen und deine anderen Hooks bleiben erhalten.

## Lizenz

[MIT](LICENSE), Copyright 2026 [Rainer Roloff](https://rainerroloff.de).
