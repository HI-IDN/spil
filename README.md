# Spil

Real-world datasets from the [BoardGameGeek](https://boardgamegeek.com) XML API,
built for teaching at the Industrial Engineering Department, University of Iceland.

> **Status:** placeholder — awaiting approval of our BGG XML API application.

## Why *spil*?

*Spil* is the Icelandic word for a game, covering board games and card games
alike — exactly the range of data this project works with. Board gamers will
recognize its German cousin *Spiel*, familiar from the Spiel des Jahres award
and the SPIEL fair in Essen. A short name from home, for a project built at
the University of Iceland.

## Aim

Show students how a real-world API becomes a real-world dataset: requesting data
from the BGG XML API, parsing it, and shaping it into datasets ready for analysis —
graphs, networks, ratings, and play statistics — for use in course material and
assignments, e.g. [Information Engineering (IÐN302G)](https://github.com/HI-IDN/IDN302G)
and [Business Intelligence (IÐN610M)](https://github.com/HI-IDN/IDN610M).

## Scope

- **Fetch scripts** that download board game data (plays, collections, game
  metadata) from the BGG XML API. The scripts contain no credentials: anyone
  running them must supply their own API token from their own
  [registered BGG application](https://boardgamegeek.com/applications).
- **Derived datasets** (CSV) committed to the repository and refreshed roughly
  once a year before semester start. Students work with these prepared
  datasets and do not query the API themselves.
- **A report** of worked examples built from the datasets, published as a
  static documentation site (GitHub Pages) and updated on the same yearly
  cadence.

> [!NOTE]
> **Out of scope:** no dynamic service, no live API-backed website, and no
> mirror of BGG's database — the docs site is static content regenerated at
> each refresh, alongside scripts, datasets, and teaching examples.

## Install and use

`spil` is a small Python package (standard library only, Python 3.10+):

```bash
pip install git+https://github.com/HI-IDN/spil.git
```

Get a token from your own
[registered BGG application](https://boardgamegeek.com/applications), then
either set it as `BGG_TOKEN` or put it in a `.bgg_token` file in the folder
you run from (never commit it). Sync a user's plays, collection and game links:

```bash
spil-sync USERNAME                  # writes ./data/*.csv and ./data/bgg.sqlite
spil-sync USERNAME --data-dir out   # somewhere else
spil-sync USERNAME --skip-links     # skip expansion/reimplementation lookups
```

Or from Python:

```python
from pathlib import Path
from spil import sync, build_sqlite
from spil.bgg import load_token

sync("USERNAME", Path("data"), load_token())
```

The CSVs are stably sorted, so each re-sync gives a minimal git diff. Every
sync fetches everything from scratch, which also picks up edited and deleted
plays. The SQLite database is a disposable copy rebuilt from the CSVs.

For a personal use case built on this package, see
[tungufoss/spil](https://tungufoss.github.io/spil/): a weekly GitHub Action
syncs one user's data and publishes a Quarto report to GitHub Pages.

## Plans

The next step is a network of Icelandic board gamers, starting from a BGG
guild of Icelandic players. The idea is to collect the same data for each
member, then:

- find groups who play together, from shared plays
- measure how connected everyone is
- suggest connections between players, based on overlapping plays and
  collections

This is not started yet. Members would be included by consent only.

## Data attribution

Data is sourced from [BoardGameGeek](https://boardgamegeek.com) via their XML
API under a non-commercial license, in accordance with the
[BGG XML API terms of use](https://boardgamegeek.com/xmlapi/termsofuse).

[![Powered by BGG](assets/powered-by-bgg.png)](https://boardgamegeek.com)
