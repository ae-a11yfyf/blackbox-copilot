# Publier Blackbox Co-Pilot sur GitHub (dépôt + Release de l'exécutable)

Toutes les commandes se lancent dans **PowerShell**, ouvert dans le dossier du projet : dans l'Explorateur Windows, faites un clic droit dans le dossier `blackbox-copilot` puis **Ouvrir dans le Terminal**.

Compte GitHub : `ae-a11yfyf` — dépôt : https://github.com/ae-a11yfyf/blackbox-copilot

---

## 0. Prérequis (une seule fois)

Git et GitHub CLI (`gh`) doivent être installés :

```powershell
git --version
gh --version
```

Si `gh` manque : `winget install --id GitHub.cli`, puis rouvrez PowerShell.

Connectez GitHub CLI à votre compte (choisissez *GitHub.com* > *HTTPS* > *Login with a web browser*) :

```powershell
gh auth login
```

**Protégez votre adresse e-mail.** Chaque commit contient l'e-mail de son auteur, et il devient public avec le dépôt.

1. Sur github.com, ouvrez *Settings* > *Emails* et cochez **Keep my email addresses private**.
2. Lancez les commandes ci-dessous : elles récupèrent votre identifiant numérique GitHub et configurent l'adresse anonyme `…@users.noreply.github.com` fournie par GitHub.

```powershell
$githubId = gh api user --jq .id
git config --global user.name "ae-a11yfyf"
git config --global user.email "$githubId+ae-a11yfyf@users.noreply.github.com"
git config --global user.email
```

La dernière commande doit afficher une adresse du type `12345678+ae-a11yfyf@users.noreply.github.com`.

---

## 1. Créer le dépôt vide sur GitHub

1. Connectez-vous sur https://github.com, cliquez sur **+** (en haut à droite), puis **New repository**.
2. **Repository name** : `blackbox-copilot`.
3. **Description** (facultatif) : *Analyse automatique des logs Blackbox Betaflight : diagnostic clair et correctif CLI prêt à coller.*
4. Cochez **Public**.
5. Ne cochez **rien** dans *Initialize this repository with* (pas de README, pas de .gitignore, pas de licence) : le projet les contient déjà.
6. Cliquez sur **Create repository**.

---

## 2. Initialiser Git et vérifier qu'aucune donnée personnelle ne part

```powershell
git init -b main
git add .
git status --short
```

Vérifiez la liste affichée : elle **ne doit contenir** ni `data/`, ni `.venv/`, ni `dist/`, ni aucun fichier `.log`, `.BFL`, `.BBL` ou `.TXT`.

Contrôle automatique (ces deux commandes ne doivent **rien** afficher) :

```powershell
git ls-files --cached | Select-String -Pattern '^(data|dist|build|\.venv)/'
git ls-files --cached | Select-String -Pattern '\.(log|bfl|bbl|csv|spec)$'
```

Pour voir quelle règle protège chaque élément :

```powershell
git check-ignore -v data/batteries.json dist/BlackboxCoPilot.exe .venv/pyvenv.cfg
```

---

## 3. Premier commit et envoi sur GitHub

```powershell
git commit -m "feat: première version publique de Blackbox Co-Pilot"
git remote add origin https://github.com/ae-a11yfyf/blackbox-copilot.git
git push -u origin main
```

Rafraîchissez la page du dépôt : le code et le `README.md` s'affichent.

---

## 4. Compiler la version finale de l'exécutable

```powershell
.venv\Scripts\python build_exe.py --test
```

Attendez `"ok": true` à la fin (2 à 4 minutes). L'exécutable est prêt dans `dist\BlackboxCoPilot.exe`.

Empreinte SHA-256, à publier pour que chacun puisse vérifier son téléchargement :

```powershell
(Get-FileHash dist\BlackboxCoPilot.exe -Algorithm SHA256).Hash
```

---

## 5. Créer la Release GitHub avec l'exécutable

```powershell
$sha = (Get-FileHash dist\BlackboxCoPilot.exe -Algorithm SHA256).Hash
$notes = @"
Première version publique de Blackbox Co-Pilot.

Téléchargez BlackboxCoPilot.exe ci-dessous puis double-cliquez dessus (Windows 10/11 64 bits, aucune installation).
Si Windows SmartScreen s'affiche : Informations complémentaires, puis Exécuter quand même.

SHA-256 : $sha
"@
gh release create v1.0.0 dist\BlackboxCoPilot.exe --repo ae-a11yfyf/blackbox-copilot --title "Blackbox Co-Pilot v1.0.0" --notes $notes
```

Vérifiez sur https://github.com/ae-a11yfyf/blackbox-copilot/releases : `BlackboxCoPilot.exe` apparaît dans les *Assets* et n'importe qui peut le télécharger.

---

## 6. Publier une mise à jour plus tard

```powershell
git add .
git commit -m "fix: description de la correction"
git push
.venv\Scripts\python build_exe.py --test
gh release create v1.0.1 dist\BlackboxCoPilot.exe --repo ae-a11yfyf/blackbox-copilot --title "Blackbox Co-Pilot v1.0.1" --notes "Corrections et améliorations."
```

Pour simplement remplacer l'exécutable d'une Release existante :

```powershell
gh release upload v1.0.0 dist\BlackboxCoPilot.exe --clobber --repo ae-a11yfyf/blackbox-copilot
```
