# Vortujo

<img src="app/vortaro.png" alt="Emblemo de Vortujo" width="96">

Vortujo estas senreta vortaro por Linukso. Ĝi montras la artikolojn de [Reta Vortaro](https://reta-vortaro.de) (ReVo) en labortabla programo, sen bezono de interreta konekto.

Vortujo ne estas oficiala programo de Reta Vortaro.

## Ebloj

- Serĉado en Esperanto kaj en ĉiuj aliaj lingvoj de ReVo per unu sama kampo.
- X-sistemo dum tajpado: `sx` tuj fariĝas `ŝ`, kaj dua `x` malfaras tion (`sxx` → `sx`).
- Serĉado sen supersignoj: ankaŭ `sipo` trovas `ŝipo`.
- Foliumado de ĉiuj vortoj laŭ alfabeto, kiam la serĉkampo estas malplena.
- Alklako de vorto en klarigo aŭ ekzemplo malfermas ĝian artikolon, ankaŭ el fleksiita formo: `hundojn` → `hundo`.
- Ligiloj inter artikoloj, kun historio por iri reen kaj antaŭen.
- Tradukoj nur en la lingvoj, kiujn vi elektis, en la ordo, kiun vi preferas, aŭ en ĉiuj lingvoj.
- Vinjetoj de ReVo por la fakoj, kaj libreto por la fonto de ĉiu ekzemplo; la nomo de la fako aŭ la fonto aperas sub la muso.
- Ĝisdatigo de la datumoj el la programo mem.
- Hela kaj malhela etosoj, kaj tiparo laŭ la sistemo aŭ laŭ via elekto.

## Uzado

Necesas 64-bita Linukso (x86_64). [Elŝutu la plej novan version](https://github.com/warut92/vortujo/releases/latest/download/Vortujo-x86_64.AppImage) aŭ [kunmetu ĝin mem](#kunmetado). Poste igu la dosieron `Vortujo-x86_64.AppImage` plenumebla kaj lanĉu ĝin:

```sh
chmod +x Vortujo-x86_64.AppImage
./Vortujo-x86_64.AppImage
```

Oni povas ankaŭ tuj serĉi vorton el la komandlinio:

```sh
./Vortujo-x86_64.AppImage hundo
```

Komence la programo montras tradukojn en la taja kaj la angla. Por ŝanĝi tion, elektu **Agordoj → Lingvoj…**, marku la deziratajn lingvojn kaj trenu ilin por ordigi.

### Ĝisdatigo de la datumoj

Elektu **Agordoj → Ĝisdatigi la datumojn**. La programo elŝutas la plej novajn artikolojn de [ReVo](https://github.com/revuloj/revo-fonto) (proksimume 40 MB) kaj mem kreas el ili novan vortaron; tio daŭras kelkajn minutojn. La nova vortaro kuŝas en `~/.local/share/vortujo/`; forigu tiun dosierujon por reveni al la datumoj de la AppImage-dosiero. Por la resto la programo ne bezonas la interreton.

### Fulmoklavoj

| Klavoj | Ago |
| --- | --- |
| `Ctrl+F` aŭ `Ctrl+L` | Iri al la serĉkampo |
| `Enter` | Malfermi la unuan rezulton |
| `Alt+←` / `Alt+→` | Reen / antaŭen en la historio |
| `Ctrl+↑` / `Ctrl+↓` | Antaŭa / sekva vorto en la listo |
| `Ctrl++` / `Ctrl+-` | Pligrandigi / malgrandigi la tiparon |
| `Ctrl+0` | Defaŭlta grando de la tiparo |
| `Ctrl+,` | Malfermi la agordojn |

## Kunmetado

Necesas interreta konekto, `git`, `curl`, kaj Python 3 kun `pip` kaj `lxml`. La skripto ankaŭ kopias la bibliotekojn `libxcb-*` kaj `libxkbcommon*` el `/usr/lib/x86_64-linux-gnu`, do ĝi supozas sistemon similan al Debiano aŭ Ubuntu.

```sh
./build_appimage.sh
```

La skripto elŝutas la fontojn de ReVo kaj la bezonatajn ilojn, kreas la datumbazon kaj kunmetas `Vortujo-x86_64.AppImage`. La elŝutitaj dosieroj restas en `build/` por posta uzo. Alian dosierujon oni povas indiki per la medivariablo `BUILD`, kiel absolutan vojon.

Por kunmeti kun la plej novaj datumoj de ReVo:

```sh
./build_appimage.sh --update
```

### Lanĉi el la fontkodo

Post la kunmetado oni povas lanĉi la programon rekte, se PyQt5 estas instalita:

```sh
VORTARO_DB=build/revo.db python3 app/vortaro.py
```

## Strukturo

| Dosiero | Enhavo |
| --- | --- |
| `app/vortaro.py` | La programo kaj ĝia grafika interfaco |
| `app/textkey.py` | X-sistemo, serĉŝlosiloj kaj alfabeta ordigo |
| `app/smb/` | Vinjetoj de la fakoj (el ReVo) kaj la libreto por fontindikoj (`fnt.png`) |
| `app/lemma.py` | Trovas la vortaran formon de vorto en teksto |
| `app/update.py` | Elŝutas novajn datumojn kaj kreas el ili datumbazon |
| `app/build_db.py` | Konvertas la XML-artikolojn de ReVo al datumbazo SQLite |
| `build_appimage.sh` | Elŝutas ĉion necesan kaj kunmetas la AppImage-dosieron |

## Permesiloj

- La enhavo de la vortaro kaj la vinjetoj de la fakoj venas de [Reta Vortaro](https://reta-vortaro.de), laŭ la permesilo GPL-2.0.
- La grafika interfaco uzas PyQt5, laŭ la permesilo GPL-3.0, kaj lxml, laŭ la permesilo BSD.
