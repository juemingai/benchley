#!/usr/bin/env bash

set -Eeuo pipefail

readonly PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
readonly COMPOSE_FILE="${PROJECT_ROOT}/compose.yaml"

print_usage() {
  cat <<USAGE
用法：$(basename "$0") <命令>

命令：
  start   构建并在后台启动服务，等待健康检查通过
  stop    停止服务并保留容器和数据
USAGE
}

check_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    printf '错误：未找到 docker 命令，请先安装 Docker。\n' >&2
    exit 1
  fi

  if ! docker compose version >/dev/null 2>&1; then
    printf '错误：当前 Docker 不支持 docker compose，请安装 Docker Compose 插件。\n' >&2
    exit 1
  fi
}

run_compose() {
  docker compose \
    --project-directory "$PROJECT_ROOT" \
    --file "$COMPOSE_FILE" \
    "$@"
}

main() {
  local command="${1:-}"

  case "$command" in
    start)
      check_docker
      run_compose up --detach --build --wait
      ;;
    stop)
      check_docker
      run_compose stop
      ;;
    -h|--help|help)
      print_usage
      ;;
    *)
      print_usage >&2
      exit 2
      ;;
  esac
}

main "$@"
