# Polaris

![MSC Polaris](polaris-logo.png)

The mark is MSC Polaris for CMDS: a Canada-centred globe under the aurora, forecast panels in orbit, and the maple-leaf figure on the ridge. It is the project logo.

[Watch MSC Polaris Demo (MP4)](https://github.com/ECCC-MSC/polaris/releases/download/v0.1.0-demo/Polaris-Demo-V1.mp4)

Model fields on a deck.gl globe. boreal.io opens the run and aether remaps the source grid, including rotated lat-lon, onto a 0.5° globe. Humidex and wind speed are not read from the file. boreal.postproc calculates them on the fly when those layers are requested: humidex from `TT` and `TD`, wind from `UU` and `VV`. Gray, blue-white-red, and jet are applied at the same time, scaled to that frame.

```bash
# If your site publishes pixi via SSM, set pixi_ssm in site.local.yaml (see site.local.yaml.example).
# Otherwise ensure `pixi` is on PATH.
pixi install
export GDPS_FST_DIR=/path/to/gdps/.../pres   # or gdps_fst_dir in site.local.yaml
pixi run serve
```

Open `http://127.0.0.1:8741/`. Two layers: a GDPS field, and a calculated overlay (humidex by default).

Deploy (Docker / reverse proxy): [docs/deploy.md](docs/deploy.md).
Upstream demo and suite deps: [docs/INSPIRATION.md](docs/INSPIRATION.md).

## License

MIT — see [LICENSE](LICENSE).

Mojo and MAX (Modular) are proprietary runtimes; their terms are separate from
this package license. Mojo-accelerated suite deps (aether, boreal-io,
boreal-postproc) need a Modular-compatible install (for example the max-nightly
conda channel).

