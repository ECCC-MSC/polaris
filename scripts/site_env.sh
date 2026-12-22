# Export site roots from site.local.yaml. Missing file is fine.
# shellcheck disable=SC1090
_site_yaml=""
_dir="${PWD}"
while [[ "${_dir}" != "/" ]]; do
  if [[ -f "${_dir}/site.local.yaml" ]]; then
    _site_yaml="${_dir}/site.local.yaml"
    break
  fi
  _dir="$(dirname "${_dir}")"
done
if [[ -n "${_site_yaml}" ]]; then
  while IFS= read -r _line; do
    _line="${_line%%#*}"
    _line="${_line#"${_line%%[![:space:]]*}"}"
    [[ "${_line}" == *:* ]] || continue
    _k="${_line%%:*}"
    _v="${_line#*:}"
    _v="${_v#"${_v%%[![:space:]]*}"}"
    _v="${_v%"${_v##*[![:space:]]}"}"
    _v="${_v#\"}"
    _v="${_v%\"}"
    _v="${_v#\'}"
    _v="${_v%\'}"
    [[ -z "${_v}" || "${_v}" == "null" ]] && continue
    case "${_k}" in
      pixi_ssm) export PIXI_SSM="${PIXI_SSM:-${_v}}" ;;
      conda_channel) export CMC_CONDA_CHANNEL="${CMC_CONDA_CHANNEL:-${_v}}" ;;
      ops_suites_root) export CMC_OPS_SUITES_ROOT="${CMC_OPS_SUITES_ROOT:-${_v}}" ;;
      classifier_root) export CMC_CLASSIFIER_ROOT="${CMC_CLASSIFIER_ROOT:-${_v}}" ;;
      gdps_fst_dir) export GDPS_FST_DIR="${GDPS_FST_DIR:-${_v}}" ;;
    esac
  done < "${_site_yaml}"
fi
unset _site_yaml _dir _line _k _v
