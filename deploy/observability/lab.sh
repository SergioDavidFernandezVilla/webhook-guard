#!/usr/bin/env bash
set -euo pipefail
readonly name=wg-observe
readonly ns=wg-observability
export KUBECONFIG=/tmp/wg-observe-kubeconfig
if [[ "${1:-}" == destroy ]]; then
  kind delete cluster --name "$name"
  exit 0
fi
if [[ "$#" -gt 0 && "$1" != up && "$1" != verify ]]; then
  printf '%s\n' 'Expected up, verify or destroy' >&2
  exit 2
fi
if ! kind get clusters | grep -Fxq "$name"; then
  kind create cluster --name "$name" --config deploy/observability/kind.yaml
fi
kind export kubeconfig --name "$name" --internal >&2
if [[ "${1:-up}" == verify ]]; then
  shift
  python3 bench/orders/observe.py "$@"
  exit
fi
ansible-playbook -i localhost, -c local deploy/observability/deploy.yml