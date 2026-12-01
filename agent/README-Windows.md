# Agent PMN-Manager pour Windows 11

Téléchargez et lancez [l’installateur Windows x64](https://github.com/MaarekXL/PMN-Manager/releases/tag/windows-agent-v1.0.0). Il installe l’agent pour votre compte, avec Python et .NET intégrés. Choisissez le français ou l’anglais, puis saisissez l’adresse de l’écran, le port UDP (42100 par défaut) et un ID PC libre. Vous pouvez laisser l’adresse vide et terminer la configuration plus tard.

L’agent envoie le JSON v1 du firmware PMN-Manager sur le réseau local. Le démarrage automatique, proposé par l’installateur, a lieu à l’ouverture de votre session Windows. Le menu Démarrer donne accès aux raccourcis pour lancer, arrêter et configurer l’agent. La version x64 peut s’installer sur un Windows 11 Arm64 disposant de l’émulation x64. La télémétrie matérielle sur Arm64 reste à valider.

## Vos deux machines

Si les ID sont libres, remplissez les champs de l’assistant avec ces valeurs.

| Machine | ID du PC | GPU principal | Deuxième GPU | ID du deuxième GPU |
|---|---:|---|---|---:|
| Poste local | 0 | `RTX 4070` | `UHD` | 1 |
| Techmaster | 2 | `A750` | `RX 7600` | 3 |

L’écran affiche un GPU par fiche. Sélectionnez une fiche dans **PCs** avec **Show on display**. Laissez le GPU principal vide pour choisir automatiquement la carte qui expose le plus de mémoire vidéo dédiée. Les sélecteurs acceptent un fragment de nom unique ou l’index de `--list-gpus`.

## Vérifier les GPU et la configuration installée

Ouvrez PowerShell dans le dossier d’installation. Le dossier par défaut est `%LOCALAPPDATA%\Programs\PMN Manager Agent`.

```powershell
.\PMN-Agent.exe --list-gpus
.\PMN-Agent.exe --installed --sample
```

`--sample` affiche les mesures localement. Pour appliquer un changement dans `agent.ini`, arrêtez puis relancez l’agent avec les raccourcis du menu Démarrer. Consultez `agent.log` dans le dossier d’installation en cas de problème. Vous pouvez relancer l’installateur pour modifier les valeurs ou le démarrage automatique. Retirez l’agent depuis **Paramètres > Applications > Applications installées**.

## Mesures

- Les compteurs Windows séparent la charge par GPU. Le pilote de chaque carte doit être actif dans Windows.
- Sur NVIDIA, l’agent utilise aussi `nvidia-smi` pour la charge, la température, la fréquence et la puissance.
- `--sensors` démarre le lecteur local de [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/tag/v0.9.6). Il complète les relevés AMD et Intel, et peut fournir la température et la puissance du CPU lorsque ces capteurs sont accessibles. Les relevés disponibles varient selon le pilote, le matériel et le compte Windows. L’agent fonctionne avec un compte standard et n’installe aucun pilote.
- Les valeurs indisponibles s’affichent à `null` dans le JSON et sous forme de tirets sur l’écran. La vitesse du ventilateur CPU reste indisponible dans cette version.
- `--storage 'C:\'` limite les relevés à un volume. Par défaut, l’agent additionne les volumes fixes montés avec une lettre de lecteur. `--interface 'Ethernet'` fixe l’interface réseau. Par défaut, la route vers l’écran choisit l’interface. `--interval` accepte 0,25 à 5 secondes, avec un point comme séparateur décimal.

## Installation silencieuse

```powershell
.\PMN-Manager-Agent-Setup-1.0.0-x64.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DISPLAY=192.0.2.10 /PCID=2 /PCNAME=Techmaster /GPU=A750 '/GPU2=RX 7600' /GPUID2=3 /TASKS=autostart
```

Remplacez l’adresse d’exemple. Utilisez `/TASKS=!autostart` pour désactiver le lancement à l’ouverture de session. `/UDPPORT=42100` permet de préciser un autre port. L’agent en arrière-plan démarre à la fin de l’installation silencieuse si le démarrage automatique est activé et qu’une adresse est configurée.

## Compiler l’installateur depuis les sources

Utilisez un Python Windows x64, le SDK .NET 10 et Inno Setup 6.7.4. Lancez PowerShell à la racine du dépôt et adaptez le chemin de `ISCC.exe`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install psutil==7.2.2 pyinstaller==6.22.3 Pillow==12.2.0
.\agent\build-windows-installer.ps1 -Python .\.venv\Scripts\python.exe -ISCC 'C:\Program Files (x86)\Inno Setup 6\ISCC.exe' -OutputDirectory .\dist -BuildDirectory .\build
```
