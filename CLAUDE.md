\# Spécifications Techniques \& Physique Betaflight - Blackbox Co-Pilot



\## 1. Philosophie du produit

\- \*\*Public cible :\*\* Pilote FPV souhaitant des réglages de niveau ingénieur sans avoir à interpréter des courbes complexes.

\- \*\*Règle d'UX :\*\* L'interface doit fonctionner en 3 étapes : (1) Glisser-déposer le fichier `.BFL`/`.TXT`, (2) Lire le diagnostic clair ("Score de santé" + problèmes classés par gravité), (3) Copier-coller le bloc CLI généré. Les graphiques avancés (FFT, Step Response) sont accessibles dans un onglet "Mode Expert" pour ne pas surcharger l'écran principal.



\## 2. Lecture \& Extraction des Logs (`core/parser.py`)

\- Utiliser `orangebox.Parser` pour lire les logs binaires `.BFL` / `.BBL` / `.TXT`.

\- \*\*Extraction des headers CLI :\*\* Parser les en-têtes du log pour récupérer les valeurs exactes au moment du vol : `p\_roll`, `i\_roll`, `d\_roll`, `f\_roll` (idem pitch/yaw), `d\_min\_roll`, `dterm\_lpf1\_dyn\_min\_hz`, `dterm\_lpf1\_dyn\_max\_hz`, `gyro\_lpf1\_dyn\_min\_hz`, `dyn\_notch\_min\_hz`, `dyn\_notch\_max\_hz`, `dyn\_notch\_count`, `vbat\_sag\_compensation`, `feedforward\_smooth\_factor`, `iterm\_relax\_cutoff`, `debug\_mode`, `looptime`.

\- \*\*Fréquence d'échantillonnage réelle (`Fs`) :\*\* Calculer `Fs = 1e6 / np.median(np.diff(time\_us))`. Si `Fs < 1000` Hz, lever un avertissement ("Fréquence Blackbox trop basse, risque d'aliasing").

- **Trames de tête invalides :** les premières trames d'un log binaire peuvent porter un horodatage incohérent (temps qui recule puis saut de plusieurs minutes avant la première I-frame valide). Tout incident de ce type dans les 64 premières trames est ignoré (`valid_start`) avant de calculer `Fs` et la durée. Les champs lents et GPS (`rssi`, `failsafePhase`, `rxSignalReceived`, `GPS_*`) valent NaN avant leur première trame, puis sont prolongés par leur dernière valeur.

- **Logs tronqués :** si la fin du fichier est abîmée (batterie débranchée, écriture SD interrompue), toutes les trames lisibles avant l'incident sont conservées et l'avertissement « Log tronqué » est affiché. Les trames sont décodées par blocs NumPy (8 octets par valeur) pour que les gros logs tiennent en mémoire.

\- \*\*Vérification du Debug Mode :\*\* Vérifier si `debug\_mode == GYRO\_SCALED`. Si oui, utiliser `debug\[0..2]` comme Gyro Brut (pré-filtrage) et `gyroADC\[0..2]` comme Gyro Filtré. Sinon, basculer automatiquement en mode dégradé (analyse post-filtrage uniquement sur `gyroADC` et `axisD`) et afficher la commande `set debug\_mode = GYRO\_SCALED` à activer pour le prochain vol.



\## 3. Profilage Automatique du Drone (`core/profiler.py`)

\- \*\*Détection du nombre de cellules ($S$) :\*\* Prendre le 95e percentile de `vbatLatest` (divisé par 100 ou 10 selon l'échelle Betaflight pour obtenir des Volts). Diviser par `4.25` et arrondir à l'entier le plus proche (`1S`, `2S`, `3S`, `4S`, `6S`).

\- \*\*Classification du gabarit :\*\*

&#x20; - Si `1S` ou `2S` : Profil \*\*Tiny Whoop / Micro\*\* (résonance châssis attendue : 45-95 Hz, bruit moteur : 220-550 Hz, latence filtre cible < 3.5 ms).

&#x20; - Si `4S` ou `6S` : Profil \*\*5 pouces / Freestyle-Race\*\* (résonance châssis attendue : 100-170 Hz, bruit moteur : 100-260 Hz, latence filtre cible < 4.5 ms).



\## 4. Algorithmes de Traitement du Signal (`core/signal\_proc.py`)

Filtrer d'abord les phases au sol : ne conserver que les échantillons où `rcCommand\[3]` (Throttle) > 1150 (drone en vol actif).



\### A. Analyse Spectrale (Welch PSD) \& Filtres

\- Calculer la densité spectrale de puissance (`scipy.signal.welch`, `nperseg=int(Fs)` pour une résolution de 1 Hz) sur `debug\[0..1]` (brut), `gyroADC\[0..1]` (filtré) et `axisD\[0..1]`.

\- \*\*Résonance châssis :\*\* Détecter le pic maximal fixe (indépendant du throttle) entre 40 Hz et 180 Hz.

\- \*\*Calcul du retard de phase (Phase Lag) :\*\* Si `debug` est disponible, calculer l'intercorrélation croisée (`scipy.signal.correlate`) sur des fenêtres glissantes de 0.5 s entre `debug\[0]` et `gyroADC\[0]` pour mesurer le retard exact en millisecondes ($\\Delta t = \\text{lag} / Fs \\times 1000$).

\- \*\*Bruit Term D (Chauffe moteur) :\*\* Calculer l'énergie RMS de `axisD\[0..1]` au-dessus de 150 Hz.



\### B. Diagnostic Mécanique Moteurs (Priorité 2 — secondaire, voir §6)

\- Calculer la FFT de `motor\[0]`, `motor\[1]`, `motor\[2]`, `motor\[3]`.

\- Comparer la puissance spectrale de chaque moteur entre 100 Hz et 400 Hz et son régime moyen. Si un moteur tourne en moyenne à \*\*+15 %\*\* de régime par rapport à la médiane des 3 autres en vol stationnaire/ligne droite, ou si sa vibration 100-400 Hz dépasse la médiane des autres de \*\*+6 dB (≈ +100 % d'amplitude)\*\* $\\rightarrow$ \*\*petite alerte secondaire discrète\*\* (hélice tordue, cloche voilée, moteur usé). Elle ne bloque AUCUNE recommandation Filtres/PID et n'entre pas dans la note de santé ; elle est seulement rappelée dans la colonne « Risque » du tableau CLI quand une hausse de P ou de D est proposée.



\### C. Déconvolution de Wiener (Step Response PID)

\- Découper le vol en segments de 1.5 s où `abs(setpoint\[0..1])` dépasse 100 deg/s (manœuvres actives).

\- Calculer la Step Response par déconvolution fréquentielle régularisée (Wiener) :

&#x20; $$H(f) = \\frac{S\_{xy}(f)}{S\_{xx}(f) + \\lambda}$$

&#x20; où $X$ est `setpoint` et $Y$ est `gyroADC`, puis transformée de Fourier inverse (`irfft`) et intégration cumulée.

\- Extraire 3 métriques clés sur Roll et Pitch :

&#x20; 1. \*\*Temps de montée (Rise Time) :\*\* Temps pour atteindre 90 % de la consigne (cible : 25-40 ms sur whoop, 30-50 ms sur 5").

&#x20; 2. \*\*Overshoot (%) :\*\* Pic maximal au-dessus de `1.0` (cible : < 8 %).

&#x20; 3. \*\*Bounceback :\*\* Oscillation secondaire après retour à `1.0` (amplitude > 5 %).



\### D. Détection du Propwash

\- Repérer les événements où `Throttle` chute sous 25 % pendant > 0.3 s puis remonte > 60 % en < 0.2 s.

\- Mesurer l'énergie de `gyroADC` dans la bande \*\*20-75 Hz\*\* dans les 0.4 s suivant la remise de gaz.



\### E. Analyse Batterie \& Voltage Sag

\- Isoler les pics d'appel de courant (`amperageLatest` max). Calculer la résistance interne estimée $R\_{\\text{int}} = \\Delta V / \\Delta I$.

\- Mesurer le rapport entre `vbatLatest` et le régime moteur max en début vs fin de vol pour calculer le `vbat\_sag\_compensation` optimal (entre 0 et 100).



\## 5. Règles de Génération CLI (`cli\_generator.py`)

\- Ne JAMAIS inventer de valeurs arbitraires : toujours partir des valeurs lues dans l'en-tête du log et appliquer des coefficients bornés (max ±20 % par itération pour la sécurité du matériel).

\- Si `Bruit Term D` est bas ET `Phase Lag > cible` : augmenter `dterm\_lpf1\_dyn\_min\_hz` et `gyro\_lpf1\_dyn\_min\_hz` de +15 Hz (réduit le propwash).

\- Si `Bruit Term D` est élevé : baisser `dterm\_lpf1\_dyn\_min\_hz` de -15 Hz (protège les moteurs).

\- Si `Overshoot > 10 %` : réduire `p\_roll`/`p\_pitch` de 10 % ou augmenter `d\_roll`/`d\_pitch` de 10 %. Choix : augmenter le D (et `d\_min`/`d\_max` du même facteur) quand le bruit D est bas ; sinon réduire le P.

\- Si `Rise Time > cible` et `Overshoot < 3 %` : augmenter `f\_roll`/`f\_pitch` (FeedForward) de 12 % et `p\_roll`/`p\_pitch` de 8 %.

- Filtre RPM (`dshot_bidir`, `rpm_filter_harmonics`), Dynamic Idle (`dyn_idle_min_rpm`) et `thrust_linear` : JAMAIS dans le bloc `set` automatique, quelle que soit leur valeur (compatibilité ESC/moteurs à vérifier par le pilote). Ils apparaissent uniquement dans la carte « Conseils avancés » : explication, prérequis et commande manuelle suggérée (pour `dyn_idle_min_rpm` déjà actif avec propwash marqué : +10 % depuis la valeur du log, borné à +20 % ; s'il vaut 0, conseil d'activation sans valeur inventée). Ils n'entrent pas dans la note de santé.

- `vbat_sag_compensation` (échelle 0-100) : pas borné à ±20 points par itération, puisque ±20 % de 0 vaut 0.

- Précéder chaque `set` d'une ligne de commentaire ASCII `# ...` (le CLI Betaflight ignore les lignes `#`).

\- Terminer systématiquement le bloc CLI par `save`.


## 6. Hiérarchie des priorités d'analyse

### Priorité 1 — Tuning & stabilité (cœur de l'app)

Objectif : éliminer tremblements, bruit et propwash, améliorer la réactivité, protéger les moteurs thermiquement. Le diagnostic est présenté en 3 piliers, toujours expliqués séparément :

1. **Filtres (Gyro & D-Term Lowpass, Dynamic Notch, RPM Filter)** : nettoient le bruit haute fréquence (hélices/moteurs) pour empêcher les moteurs de chauffer, tout en minimisant le déphasage (latence) qui crée du propwash. Indicateurs : retard de phase, bruit D > 150 Hz, résonance châssis, propwash, état du filtre RPM, `dyn_notch_count`.
2. **Boucle PID (P, I, D, D_min) & FeedForward** : supprime les tremblements basse fréquence et le rebond en fin de flip (bounceback), verrouille la trajectoire. Indicateurs : step response (montée, dépassement, bounceback).
3. **Puissance utile & dynamique (Dynamic Idle, Thrust Linear, Vbat Sag)** : maximise le punch et la tenue en virage sans saturer les moteurs. Indicateurs : saturation moteurs (un moteur ≥ 98 % alors que les gaz sont < 90 %), `dyn_idle_min_rpm`, `thrust_linear`, chute de tension, `vbat_sag_compensation`. Dynamic Idle et Thrust Linear sont expliqués dans la carte « Conseils avancés » (avec le filtre RPM), jamais corrigés automatiquement.

La note de santé ne compte que la priorité 1 (les 3 piliers).

### Priorité 2 — Mécanique moteurs (secondaire)

Voir §4.B : alerte discrète, jamais bloquante, hors note de santé.

### Note pédagogique sur les Rates

Dès que le diagnostic signale tremblements, bruit ou propwash, rappeler brièvement que les Rates (deg/s) ne règlent que la sensibilité des sticks ; ce sont les Filtres et les PID qui corrigent le comportement physique du drone.


## 7. Simulation « Avant / Après » (prédiction des courbes)

Pour chaque recommandation Filtres ou PID, calculer une courbe « Après correction » superposée en pointillés verts (`core/simulation.py`) :

- **Spectre FFT** : `PSD_après(f) = PSD_actuelle(f) × |H_nouveau(f)|² / |H_actuel(f)|²`, H = PT1 du lowpass dynamique pris à sa coupure effective au gaz médian du vol (`min + (max − min) × gaz`). Afficher le gain de latence (retard de groupe PT1 = 1 / (2π·fc), en ms) et la variation de bruit RMS (gyro > 100 Hz, D > 150 Hz, en %).
- **Step Response** : ajuster un modèle 2e ordre + zéro FeedForward + retard pur sur la réponse mesurée (moindres carrés), puis appliquer les nouveaux gains : ωn ∝ √P ; ζ ∝ (1 − β + β·D'/D) / √(P'/P) avec β = 0,6 (part de l'amortissement apportée par le D) ; constante FeedForward ∝ F/P ; retard diminué du gain de latence des filtres gyro. Si l'ajustement est mauvais (R² < 0,9), afficher une courbe cible idéale (ζ = 0,7, montée au centre de la cible) étiquetée comme telle.
- Toujours afficher les métriques avant → après (dépassement, montée, latence, bruit). Une seule itération bornée (±20 %) est simulée : rappeler qu'il faut refaire un log après chaque correctif.


## 8. Pédagogie de l'interface

- Style studio d'ingénierie : cartes structurées, typographie soignée, chiffres en police mono, thème sombre épuré.
- Sous CHAQUE graphique, un encadré en 3 lignes courtes :
  1. **Ce que montre cette courbe** (sans jargon inutile) ;
  2. **Comment lire le problème** (avec les valeurs réelles du log, ex. « un pic à 72 Hz = le châssis vibre ») ;
  3. **Ce que notre correction va changer** (impact concret en vol : moins de propwash, moteurs plus froids, arrêt plus net).
- Tableau CLI commenté : pour chaque `set` → valeur actuelle → nouvelle valeur | gain attendu en vol | risque éventuel (ex. « Surveiller la température moteur après 30 s »).


## 9. Analyses complémentaires, comparaison & workflow (`core/insights.py`)

Chaque analyse est isolée : un échec devient une note affichée en haut des résultats (message d'erreur en code, jamais interprété), jamais une erreur bloquante. Un log sans gaz au-dessus de 1150 (banc, armé au ralenti) est entièrement « Au sol ». Aucune ne modifie le bloc CLI automatique ; seules deux d'entre elles ajoutent des constats au diagnostic (voir C et B).

### A. Cartographie des zones de vol (`core/phases.py`)
- Chaque échantillon reçoit une zone, par priorité croissante : Stationnaire (rotation < 60°/s, gaz stables < 40 %/s, |accélération verticale − 1 g| < 0,2 g) → Descente (gaz < 25 %) → Manœuvre (rotation > 250°/s) → Punch (gaz > 70 %, ou montée > 150 %/s au-dessus de 40 %, ou accélération > 1,6 g) → Descente/propwash (0,4 s après chaque remise de gaz) → Au sol (hors décollage-atterrissage, ou gaz ≤ 1 % pendant ≥ 2 s). Croisière = le reste du vol. Segments < 0,25 s fusionnés.
- Accélération verticale = `accSmooth[2] / acc_1G` (en-tête) ; sans accéléromètre, découpage sur gaz + rotation.
- Métriques par zone : durée, gaz moyen, bruit gyro > 80 Hz, bruit D > 150 Hz (chauffe), oscillation 20-75 Hz, commande moteur moyenne, saturation (≥ 98 %), tension moyenne.

### B. Moteurs en détail (`core/motor_health.py`)
- Par moteur : moyenne, P95, % du temps à ≥ 98 % (vol et rattrapages = zones Manœuvre + Descente/propwash), % au ralenti mini (≤ 2 %).
- Dispersion = écart-type des 4 commandes (par zone ; au-delà de 8 % en stationnaire : alerte secondaire mécanique, jamais bloquante ni notée).
- Courant ↔ tension : corrélation et pente après retrait de la tendance lente (moyenne glissante 2 s) → R interne de contrôle et retard de la mesure de tension (intercorrélation ±200 ms).
- Constat pilier Puissance si un moteur est à 100 % pendant ≥ 5 % du temps de rattrapage.

### C. Oscillations & bounce-back sans step response (`core/oscillations.py`)
- Arrêts : stick > 200°/s (`setpoint`) ou > 200 (`rcCommand` sur vieux firmware) puis retour au centre (≤ 15 % du pic) en < 0,12 s et maintenu 0,2 s. Rebond = pic gyro opposé dans les 0,25 s / pic du mouvement. Micro-oscillation = amplitude (passe-haut 8 Hz) entre 0,1 et 0,35 s après l'arrêt, fréquence seulement si ≥ 1,5 cycle.
- Départs (avec `setpoint`) : dépassement du gyro au-dessus du plateau de consigne dans les 0,15 s.
- Propwash : fréquence dominante et RMS 20-75 Hz (filtrage passe-bande avant FFT) dans les 0,4 s après chaque remise de gaz.
- Constats pilier PID : rebond médian > 10 % (seulement sur les axes sans step response, pour ne pas compter deux fois) ; micro-oscillation médiane > 5 %.

### D. Lien radio (`core/link.py`)
- Sources : debug CRSF_LINK_STATISTICS_UPLINK (RSSI −dBm, LQ %, SNR, valeurs vérifiées par plage), champ `rssi` (0-1023 → %), drapeaux `rxSignalReceived` / `failsafePhase`, distance GPS depuis le premier point valide.
- Baisse = passage sous le seuil (LQ 70 %, RSSI −95 dBm) ≥ 30 ms pendant le vol (décollage → atterrissage, coupures de gaz comprises) ; « micro-coupure » si < 0,5 s. Part des baisses pendant les manœuvres (> 250°/s) et corrélation avec la distance.

### E. Anomalies, failsafe & brownout (`core/anomalies.py`)
- Tension par cellule : < 3,3 V ≥ 0,5 s cumulées (alerte), < 3,0 V (critique), < 2,8 V (brownout probable) ; chute ≥ 35 % en 50 ms (critique).
- Log : temps qui recule (reset, critique), trous > max(10 × période, 20 ms).
- Gyro : saturation ≥ 1950°/s (≥ 3 échantillons), ≥ 3 pics isolés > 400°/s, valeur figée ≥ 0,25 s en vol (critique).
- Courant : pics > max(1,8 × P99, P99 + 3 A). ESC (debug ESC_SENSOR_TMP) : ≥ 80 °C alerte, ≥ 100 °C critique.
- Failsafe (critique), perte de signal et lien < 50 % (alerte). Les anomalies critiques s'affichent en bandeau en haut des résultats ; elles n'entrent pas dans la note de santé.

### F. Comparaison vol A / vol B (`core/compare.py`)
- Écarts chiffrés par pilier avec verdict « mieux / moins bien / stable » (stable si |écart| < 3 % ou sous une tolérance absolue par unité : 2 pts de note, 0,1 ms, 0,5 %, 0,1 ×, 1 dB, 2 mΩ/cellule, 0,02 V/cellule), réglages Betaflight qui diffèrent, avertissements si batteries, gabarits, fréquences Blackbox ou debug_mode diffèrent. Courbes superposées (A bleu, B orange) : gyro filtré, terme D, step response, tension par cellule.

### G. Export (`core/report.py`)
- Rapport JSON (`blackbox-copilot-report`, version 1) et Markdown : métriques clés, zones de vol, pics fréquentiels (≥ 6 dB de proéminence au-dessus de 20 Hz, 5 max), constats, anomalies, réglages du log en lignes `set` (noms CLI adaptés au firmware, `looptime` exclu), correctif proposé et demande type pour une IA. L'aperçu est affiché comme du code (jamais interprété), car il contient du texte issu du log.

### H. Checklist de vol (`core/coverage.py`)
- Protocole guidé (avant / pendant / après le vol) et vérification automatique du log : GYRO_SCALED, ≥ 1 kHz, ≥ 50 s en vol (zones hors « Au sol »), stationnaire ≥ 5 s, croisière ≥ 5 s, ≥ 3 remises de gaz, ≥ 5 coups de stick par axe (obligatoires) ; capteur de courant et lien radio (optionnels). Score = part des points obligatoires couverts, affiché dans le bandeau des résultats.


## 10. Distribution Windows (`desktop_launcher.py`, `build_exe.py`)

- Le développement reste inchangé (`streamlit run app.py`). `python build_exe.py` (option `--test` pour l'auto-test) installe `requirements-desktop.txt` et produit `dist/BlackboxCoPilot.exe` (PyInstaller `--onefile --noconsole`, `--collect-all` streamlit / plotly / orangebox / webview, sources `app.py`, `pipeline.py`, `cli_generator.py`, `core/`, `ui/`, `.streamlit/config.toml`). Les fichiers intermédiaires vont dans un dossier temporaire (le projet est sous OneDrive).
- Le lanceur choisit un port libre (8501 sinon dynamique), démarre Streamlit dans un processus enfant (l'`.exe` se relance avec `--streamlit-server`, headless, 127.0.0.1, `global.developmentMode=false`, barre d'outils minimale), attend `/_stcore/health`, puis ouvre une fenêtre pywebview « Blackbox Co-Pilot » 1400×900. Fermer la fenêtre arrête le serveur ; si la fenêtre meurt brutalement, le serveur surveille le processus parent et s'arrête seul. Sans WebView2, proposition d'ouvrir le navigateur.
- Chemins (`core/paths.py`) : ressources dans `sys._MEIPASS` une fois empaqueté ; données utilisateur (`batteries.json`, journaux `blackbox_copilot.log` et `blackbox_copilot_server.log`) dans `data/` à côté de l'`.exe` ; `BLACKBOX_COPILOT_DATA_DIR` prioritaire.
- Toute nouvelle dépendance importée par l'app doit être atteignable depuis `_bundle_app_modules()` du lanceur (analyse statique PyInstaller) ou ajoutée aux options de `build_exe.py`.


## 11. Architecture des fichiers & tests

- `app.py` : point d'entrée Streamlit (onglets Analyse / Comparer / Batteries / Checklist). `pipeline.py` : log → profil → signaux → analyses complémentaires → diagnostic → CLI → simulation. `cli_generator.py` : bloc CLI borné et commenté.
- `core/` (logique pure, sans Streamlit) : lecture (`parser`, `paths`), profil (`profiler`), signal (`signal_proc`, `step_response`, `motors`, `battery`, `power`), diagnostic (`diagnostics`, `diagnostics_power`, `diagnostics_insights`, `advanced_advice`, `thresholds`), CLI (`cli_notes`, `cli_names`), simulation (`simulation`), analyses complémentaires (`insights`, `phases`, `motor_health`, `oscillations`, `link`, `anomalies`, `coverage`), comparaison et export (`compare`, `report`), flotte (`battery_store`, `fleet`), démo (`demo_log`), modèles (`models`).
- `ui/` (affichage Streamlit uniquement) : pages (`analysis_page`, `compare_page`, `battery_page`, `checklist_page`), vues (`diagnosis_view`, `cli_view`, `phases_view`, `safety_view`, `expert_view`, `export_view`), graphiques (`charts`, `insight_charts`, `compare_charts`, `fleet_charts`), pédagogie (`pedagogy`, `pedagogy_insights`), widgets (`components`, `battery_widgets`), thème (`theme`).
- Racine : `install.py` (dépendances + orangebox), `desktop_launcher.py` et `build_exe.py` (exécutable Windows), `requirements.txt`, `requirements-desktop.txt`.
- Tests (`pytest`) : unitaires par module, `tests/test_e2e_app.py` clique chaque onglet et chaque bouton via `streamlit.testing.v1.AppTest` dans un dossier de données temporaire (jamais le `data/` personnel). Les données personnelles (`data/`) et les builds (`dist/`, `build/`) sont exclus du dépôt par `.gitignore`.
