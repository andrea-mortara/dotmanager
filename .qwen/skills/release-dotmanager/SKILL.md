---
name: release-dotmanager
description: Rilascia una nuova versione di dotmanager (repo /home/andrea/dotmanager): lint/build/test, smoke suite, bump di versione, README, commit e push su GitHub, manutenzione del second brain. Usa quando l'utente dice "rilascia dotmanager", "fai la release", "pubblica la nuova versione di dotmanager", "release dotmanager X.Y.Z" — in italiano o inglese. NON usarla per il primo publish su GitHub di un progetto nuovo (quella è publish-github) né per un commit qualsiasi senza rilascio.
---

# Release di dotmanager

Porta dotmanager da codice verde a versione pubblicata: gate di qualità, bump di versione, README,
push e manutenzione del brain. Il deliverable è un commit versionale pushato sul repo pubblico più
changelog/decision/stato aggiornati nel second brain.

## Regole

- **Mai pushare con un check fallito**: ferma la procedura e riporta l'output del fallimento.
- La versione vive in **due posti** e va bumpata in entrambi: `version:` in `package.blood` e la const
  `VERSION` in `main.blood` (il commento lì dice "keep in sync with package.blood").
- Il messaggio di commit inizia con il numero di versione — `0.4.0: <sintesi>` — con corpo che divide
  Features/Fixes/Tests (convenzione del repo).
- Mai force-push; una storia divergente si riporta, non si riscrive.
- Le voci brain fanno parte del rilascio, non sono opzionali.

## Procedura

1. **Stato iniziale** — dal root del repo:

   ```sh
   git status --short && git log --oneline -1
   ```

   Segnala all'utente eventuali file sporchi. Se l'utente non ha indicato la versione, proponila:
   feature nuova → minor, fix → patch, breaking → major.

2. **Gate di qualità** — in ordine; il primo fallimento ferma tutto:

   ```sh
   blood check
   blood build
   blood test
   python3 tools/smoke.py
   python3 tools/https_smoke.py
   python3 tools/features_smoke.py
   python3 tools/update_smoke.py
   ```

   Le suite integration girano contro origin bare locali in HOME temporanei: GitHub non viene toccato.

3. **Bump di versione** — `package.blood` (`version: "X.Y.Z"`) e la const `VERSION` in `main.blood`.

4. **README** — allinea: bullet delle nuove feature in "What it does", blocco Usage (deve corrispondere
   alla const `USAGE` in `main.blood`), sezione Development (conteggio unit test e lista script in
   `tools/`).

5. **Verifica post-bump**:

   ```sh
   blood build && ./dotmanager --version
   ```

6. **Commit e push**:

   ```sh
   git add -A
   git commit -m "X.Y.Z: <sintesi>"
   git push origin main
   ```

7. **Brain (MCP `brain`)**:
   - `changelog_add` con `version: "X.Y.Z"` per il rilascio e una voce per ogni singolo cambio logico
     (type Added/Changed/Fixed/Removed, una riga user-facing);
   - `decision_add` per ogni scelta di design fatta durante il ciclo;
   - `project_update` con il nuovo `next_step`;
   - `write_note` in `projects/dotmanager/notes/` per gotchas che vale la pena ricordare.

8. **Report finale** — versione, hash del commit, numero di unit test e suite passate, push confermato.

## Failure handling

- Check fallito: riproduci con il run più piccolo che mostra il problema (una fase, non la suite
  intera), diagnostica, correggi — non saltare mai il gate per fare push.
- Push rifiutato (divergenza): riporta `git log --left-right` e fermati; rebase o force solo con ok
  esplicito dell'utente.