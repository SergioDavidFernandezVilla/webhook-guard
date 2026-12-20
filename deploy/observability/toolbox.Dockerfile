FROM docker:28-cli
ARG TARGETARCH
ARG KUBECTL_VERSION=v1.34.0
ARG KIND_VERSION=v0.30.0
ARG HELM_VERSION=v3.19.0
RUN apk add --no-cache bash curl openssl python3 py3-pip ca-certificates \
    && python3 -m venv /opt/ansible \
    && /opt/ansible/bin/pip install --no-cache-dir 'ansible-core==2.19.5' \
    && curl -fsSL "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${TARGETARCH}/kubectl" -o /usr/local/bin/kubectl \
    && curl -fsSL "https://kind.sigs.k8s.io/dl/${KIND_VERSION}/kind-linux-${TARGETARCH}" -o /usr/local/bin/kind \
    && curl -fsSL "https://get.helm.sh/helm-${HELM_VERSION}-linux-${TARGETARCH}.tar.gz" -o /tmp/helm.tar.gz \
    && tar -xzf /tmp/helm.tar.gz -C /tmp \
    && mv "/tmp/linux-${TARGETARCH}/helm" /usr/local/bin/helm \
    && chmod 0755 /usr/local/bin/kind /usr/local/bin/kubectl \
    && rm -f /tmp/helm.tar.gz
ENV PATH="/opt/ansible/bin:$PATH"
WORKDIR /work
ENTRYPOINT ["bash", "deploy/observability/lab.sh"]