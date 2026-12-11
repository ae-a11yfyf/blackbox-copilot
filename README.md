# 🛸 Blackbox Co-Pilot

**Des réglages Betaflight de niveau ingénieur, sans lire une seule courbe.**

Blackbox Co-Pilot analyse automatiquement vos logs Blackbox Betaflight (`.BFL`, `.BBL`, `.TXT`) et vous donne, en trois étapes, un diagnostic clair et un correctif CLI prêt à coller dans Betaflight Configurator. Tout s'exécute en local sur votre ordinateur : aucun log n'est envoyé sur Internet.

---

## ✨ Fonctionnalités

- **Compatible avec tous les drones Betaflight de 1S à 6S** : tiny whoops, micros 3 pouces, 5 pouces freestyle et race.
- **Détection automatique du matériel** : firmware et carte de vol (lus dans les en-têtes du log), nombre de cellules et gabarit du drone, fréquence d'échantillonnage réelle, `debug_mode`. Les logs sans `GYRO_SCALED`, anciens ou tronqués sont analysés en mode dégradé avec la marche à suivre pour le vol suivant.
- **Analyse spectrale FFT** : gyro brut vs filtré, bruit du terme D (chauffe moteur), résonance du châssis, retard des filtres, spectrogramme gaz/fréquence.
- **Step Response par déconvolution de Wiener** : temps de montée, dépassement et rebond, axe par axe.
- **Diagnostic en trois piliers** (Filtres, Boucle PID & FeedForward, Puissance utile) avec une note de santé et des explications en français simple sous chaque graphique.
- **Correctif CLI sûr et commenté** : chaque valeur part de votre configuration actuelle, ne bouge jamais de plus de ±20 % par itération, et chaque commande indique son gain attendu en vol et le risque à surveiller. Copie en un clic.
- **Prédictions visuelles Avant / Après** : courbes simulées après correction sur le spectre et la step response.
- **Analyses complémentaires** : zones de vol (stationnaire, croisière, punch, propwash, manœuvres), santé des moteurs, rebonds après les coups de stick, lien radio (LQ / RSSI), anomalies matérielles (tension critique, gyro, failsafe, brownout).
- **Comparaison de deux vols** (avant / après un changement d'hélices, de PID ou de filtres) avec écarts chiffrés et courbes superposées.
- **Suivi de flotte LiPo** : résistance interne, chute de tension et vieillissement de chaque batterie, vol après vol.
- **Export** du rapport en Markdown ou JSON (historique de réglages, ou demande de diagnostic ciblé à une IA).
- **Checklist de vol guidée** pour que chaque log soit exploitable à 100 %.

---

## 📥 Télécharger et lancer (Windows, sans installation)

1. Ouvrez la page **[Releases](https://github.com/ae-a11yfyf/blackbox-copilot/releases)** du dépôt.
2. Dans la dernière version, téléchargez **`BlackboxCoPilot.exe`**.
3. Double-cliquez sur le fichier. Aucune installation, aucun Python, aucun terminal.
4. **Windows SmartScreen** affiche peut-être « Windows a protégé votre ordinateur », car l'application n'est pas signée par un éditeur commercial :
   - cliquez sur **Informations complémentaires**,
   - puis sur **Exécuter quand même**.
5. Un écran « Démarrage du moteur d'analyse… » apparaît, puis l'application s'ouvre dans sa propre fenêtre (10 à 20 secondes au premier lancement).

**Configuration requise** : Windows 10 ou 11 (64 bits) avec le composant Microsoft Edge WebView2, déjà présent sur Windows 11 et sur la plupart des Windows 10 à jour. S'il manque, l'application propose de s'ouvrir dans votre navigateur.

Vos données (flotte de batteries, journaux) sont enregistrées dans un dossier `data` créé à côté de `BlackboxCoPilot.exe`.

> Certains antivirus signalent à tort les exécutables créés avec PyInstaller. Le code source complet est disponible dans ce dépôt, et vous pouvez compiler l'exécutable vous-même (voir plus bas).

---

## 🚀 Utilisation en 3 étapes

1. **Déposez votre log** `.BFL`, `.BBL` ou `.TXT`, ou cliquez sur *Charger un vol de démonstration* pour essayer tout de suite.
2. **Lisez le diagnostic** : note de santé, problèmes classés par gravité et explications sous chaque graphique.
3. **Collez le correctif** : *Copier le bloc CLI*, puis collez-le dans l'onglet CLI de Betaflight Configurator et validez. Le bloc se termine par `save`.

Ensuite, refaites un vol de test, touchez les moteurs après 30 secondes (tièdes = OK) et analysez le nouveau log pour l'itération suivante.

**Pour un log exploitable à 100 %** (voir l'onglet *Checklist vol*) :

- avant le vol, tapez `set debug_mode = GYRO_SCALED` puis `save` dans le CLI ;
- réglez l'enregistrement Blackbox à 1 kHz minimum (2 kHz conseillé) ;
- volez 1 à 3 minutes : stationnaire, ligne droite, quelques coupures de gaz suivies de remises plein gaz, et des rolls/flips secs.

---

## 🧭 Compatibilité

| Élément | Prise en charge |
|---|---|
| Firmware | Betaflight 4.x et 2025.x (analyse complète), 3.x (mode dégradé, sans step response) |
| Batteries | 1S à 6S, détection automatique |
| Formats | `.BFL`, `.BBL`, `.TXT` (binaire Blackbox), export `.CSV` de Blackbox Explorer |
| Logs particuliers | multi-vols (le plus long est analysé), tronqués, sans `GYRO_SCALED`, basse fréquence |

---

## 🛠️ Installation pour les développeurs

Prérequis : [Python 3.14](https://www.python.org/downloads/) et [Git](https://git-scm.com/).

```powershell
git clone https://github.com/ae-a11yfyf/blackbox-copilot.git
cd blackbox-copilot

# Environnement virtuel
py -3.14 -m venv .venv
.venv\Scripts\activate

# Dépendances (installe aussi orangebox, le lecteur de logs Blackbox)
python install.py

# Lancer l'application dans le navigateur (http://localhost:8501)
streamlit run app.py
```

`install.py` existe parce que le paquet `orangebox` déclare un point d'entrée invalide qui fait échouer un `pip install -r requirements.txt` classique : le script l'installe à part puis vérifie qu'il fonctionne.

### Tests

```powershell
python -m pytest -q
```

La suite contient des tests unitaires par module et des tests de bout en bout (`tests/test_e2e_app.py`) qui cliquent chaque onglet et chaque bouton de l'interface via `streamlit.testing.v1.AppTest`, dans un dossier de données temporaire.

### Compiler l'exécutable Windows

```powershell
python build_exe.py --test
```

Le script installe `pywebview` et `PyInstaller` (`requirements-desktop.txt`), produit `dist\BlackboxCoPilot.exe` puis lance son auto-test sans fenêtre. Le développement normal (`streamlit run app.py`) n'est pas affecté.

### Organisation du code

| Dossier / fichier | Rôle |
|---|---|
| `app.py` | Point d'entrée Streamlit |
| `pipeline.py` | Enchaînement : lecture → profil → signaux → diagnostic → CLI → simulation |
| `cli_generator.py` | Génération du bloc CLI borné et commenté |
| `core/` | Logique pure (lecture des logs, traitement du signal, diagnostic, simulation, flotte, export) |
| `ui/` | Pages, graphiques et textes pédagogiques de l'interface |
| `desktop_launcher.py`, `build_exe.py` | Fenêtre native et compilation de l'exécutable |
| `tests/` | Tests unitaires et de bout en bout |
| `CLAUDE.md` | Spécification technique détaillée (règles de calcul et seuils) |

---

## 🔒 Confidentialité

L'analyse est 100 % locale. Les logs ne quittent jamais votre ordinateur, et l'application ne collecte aucune donnée d'usage.

---

## ⚠️ Limites et précautions

- Les courbes « Après correction » sont des **estimations** issues d'un modèle ajusté sur votre vol, pas une garantie. Une seule itération prudente (±20 %) est proposée à chaque fois : refaites un log après chaque correctif.
- Vous appliquez les réglages **sous votre responsabilité**. Testez dans un endroit dégagé et vérifiez la température des moteurs après les premiers vols. Retirez les hélices pour tout essai au banc.
- Les réglages matériels (filtre RPM, Dynamic Idle, Thrust Linear) ne sont jamais modifiés automatiquement : ils sont proposés comme conseils, avec leurs prérequis.

---

## 📄 Licence

Distribué sous licence **MIT** : vous pouvez utiliser, modifier et redistribuer ce logiciel librement, à condition de conserver la mention de copyright. Voir le fichier [LICENSE](LICENSE).
