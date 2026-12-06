#!/usr/bin/env bash
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq unzip zip openjdk-17-jdk-headless libglu1-mesa > /dev/null
java -version 2>&1 | head -1
command -v unzip zip
