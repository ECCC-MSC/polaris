# Inspiration

`inspiration/polaris-demo` is the Meteo-Globe proof of concept (FastAPI, xarray, deck.gl). It is a reference for the globe, not the production app.

## What this app uses

| Library | Role |
|---------|------|
| boreal-io | `open_fst` for the model run. |
| aether | Remap, including rotated lat-lon, onto the globe grid. |
| boreal-postproc | Humidex (`TT`, `TD`) and wind (`UU`, `VV`) computed on request. |
| boreal-colormaps | Gray, blue-white-red, and jet ramps. |
| deck.gl | Globe rendering (from the demo). |
| Natural Earth | Coastlines in the demo thesis. |

There is no CI in this repo. Editable checkouts are `../boreal-io`, `../boreal-postproc`, and `../boreal-colormaps` (see `pixi.toml`). Deploy notes: [DEPLOY_AZATHOTH2.md](DEPLOY_AZATHOTH2.md).
