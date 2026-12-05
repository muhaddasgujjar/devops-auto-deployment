"""Per-project Kubernetes resources and plain-language diagnosis of failed rollouts. Pure functions."""
import base64
import hashlib
import json

MANAGED = 'release-lab'


def namespace_for(slug):
    return 'rl-' + slug


def public_host(slug, ingress):
    return f"{slug}.{ingress['base_domain']}"


def secret_tag(ids):
    """Short name suffix for one set of secret versions; any changed value gives a new Secret object."""
    return hashlib.sha256(json.dumps(ids, sort_keys=True).encode()).hexdigest()[:12] if ids else None


def render(deployment, ingress=None, redact=False):
    """Resources for one project version. Deterministic: the same deployment and ingress settings always render identically.

    ingress (optional): {'class_name', 'base_domain', 'controller_namespace', 'controller_labels'} gives the project a public host.
    Secrets: settings['secrets'] pins {name: version id}; deployment['secret_values'] holds the plaintext the deployer received.
    redact=True renders version ids in place of values, for a digest that cannot be used to guess a secret."""
    slug, number, settings = deployment['project'], deployment['number'], deployment['settings']
    ns, port = namespace_for(slug), settings['port']
    selector = {'app.kubernetes.io/name': slug}
    labels = {**selector, 'app.kubernetes.io/managed-by': MANAGED}
    env = dict(settings.get('env') or {})
    env.setdefault('PORT', str(port))   # many frameworks read PORT; an explicit project value wins
    secret_ids, tag = dict(settings.get('secrets') or {}), secret_tag(settings.get('secrets'))
    if secret_ids and not redact and set(deployment.get('secret_values') or {}) != set(secret_ids):
        raise ValueError('The values of the secrets pinned by this deployment were not supplied')
    env_list = [{'name': k, 'value': v} for k, v in env.items()] + [
        {'name': k, 'valueFrom': {'secretKeyRef': {'name': f'app-secrets-{tag}', 'key': k}}} for k in secret_ids]
    cpu, memory, replicas = settings['cpu_millicores'], settings['memory_mib'], settings['replicas']
    # Probes send Host: localhost instead of the pod's changing IP, which frameworks with host checks
    # (Django ALLOWED_HOSTS, Rails host authorization) reject with 400 although the app is healthy.
    probe = lambda path, **extra: {'httpGet': {'path': path, 'port': 'http', 'httpHeaders': [{'name': 'Host', 'value': 'localhost'}]},
                                   'timeoutSeconds': 3, **extra}
    pod_labels = {**labels, 'release-lab/deployment': str(number), 'release-lab/build': str(deployment['build_number'])}
    resources = [
        {'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': ns, 'labels': {
            **labels, 'pod-security.kubernetes.io/enforce': 'baseline', 'pod-security.kubernetes.io/warn': 'restricted'}}},
        # Room for every replica plus one surge pod during updates, and a little headroom for debug/probe pods.
        {'apiVersion': 'v1', 'kind': 'ResourceQuota', 'metadata': {'name': 'project-limits', 'namespace': ns, 'labels': labels},
         'spec': {'hard': {'pods': str(replicas * 2 + 3), 'limits.cpu': f'{cpu * (replicas + 1) + 200}m',
                           'limits.memory': f'{memory * (replicas + 1) + 128}Mi'}}},
        # Pods that declare no resources (e.g. kubectl run for debugging) get small defaults instead of being rejected by the quota.
        {'apiVersion': 'v1', 'kind': 'LimitRange', 'metadata': {'name': 'defaults', 'namespace': ns, 'labels': labels},
         'spec': {'limits': [{'type': 'Container', 'default': {'cpu': '100m', 'memory': '64Mi'},
                              'defaultRequest': {'cpu': '25m', 'memory': '32Mi'}}]}},
        *([{'apiVersion': 'v1', 'kind': 'Secret', 'type': 'Opaque', 'immutable': True,
            'metadata': {'name': f'app-secrets-{tag}', 'namespace': ns, 'labels': {**labels, 'release-lab/secrets': tag}},
            'data': {k: base64.b64encode((f'version:{v}' if redact else deployment['secret_values'][k]).encode()).decode()
                     for k, v in sorted(secret_ids.items())}}] if secret_ids else []),
        {'apiVersion': 'v1', 'kind': 'ServiceAccount', 'metadata': {'name': 'app', 'namespace': ns, 'labels': labels},
         'automountServiceAccountToken': False},
        {'apiVersion': 'apps/v1', 'kind': 'Deployment', 'metadata': {'name': 'app', 'namespace': ns, 'labels': labels,
                                                                     'annotations': {'release-lab/image': deployment['image']}},
         'spec': {'replicas': replicas, 'revisionHistoryLimit': 5, 'progressDeadlineSeconds': 180, 'selector': {'matchLabels': selector},
                  # Never drop below the requested capacity: new pods must become ready before old ones stop.
                  'strategy': {'type': 'RollingUpdate', 'rollingUpdate': {'maxUnavailable': 0, 'maxSurge': 1}},
                  'template': {'metadata': {'labels': pod_labels}, 'spec': {
                      'serviceAccountName': 'app', 'automountServiceAccountToken': False, 'enableServiceLinks': False,
                      'terminationGracePeriodSeconds': 20,
                      'securityContext': {'seccompProfile': {'type': 'RuntimeDefault'}},
                      'containers': [{
                          'name': 'app', 'image': deployment['image'], 'imagePullPolicy': 'IfNotPresent',
                          'ports': [{'name': 'http', 'containerPort': port}],
                          'env': sorted(env_list, key=lambda item: item['name']),
                          'startupProbe': probe(settings['health_path'], periodSeconds=2, failureThreshold=45),
                          'readinessProbe': probe(settings['readiness_path'], periodSeconds=5, failureThreshold=3),
                          'livenessProbe': probe(settings['health_path'], periodSeconds=10, failureThreshold=3),
                          'resources': {'requests': {'cpu': f'{max(25, cpu // 4)}m', 'memory': f'{memory}Mi'},
                                        'limits': {'cpu': f'{cpu}m', 'memory': f'{memory}Mi'}},
                          'securityContext': {'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}},
                      }]}}}},
        {'apiVersion': 'v1', 'kind': 'Service', 'metadata': {'name': 'app', 'namespace': ns, 'labels': labels},
         'spec': {'selector': selector, 'ports': [{'name': 'http', 'port': 80, 'targetPort': 'http'}]}},
    ]
    # Only same-namespace pods, namespaces labelled as ingress and (when configured) the ingress controller pods may connect.
    # Egress isolation is Phase 2.
    sources = [{'podSelector': {}}, {'namespaceSelector': {'matchLabels': {'release-lab/ingress': 'true'}}}]
    if ingress:
        sources.append({'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': ingress['controller_namespace']}},
                        'podSelector': {'matchLabels': dict(ingress['controller_labels'])}})
        resources.append({'apiVersion': 'networking.k8s.io/v1', 'kind': 'Ingress', 'metadata': {'name': 'app', 'namespace': ns, 'labels': labels},
                          'spec': {'ingressClassName': ingress['class_name'], 'rules': [{'host': public_host(slug, ingress), 'http': {'paths': [
                              {'path': '/', 'pathType': 'Prefix', 'backend': {'service': {'name': 'app', 'port': {'name': 'http'}}}}]}}]}})
    resources.append({'apiVersion': 'networking.k8s.io/v1', 'kind': 'NetworkPolicy', 'metadata': {'name': 'app-ingress', 'namespace': ns, 'labels': labels},
                      'spec': {'podSelector': {'matchLabels': selector}, 'policyTypes': ['Ingress'], 'ingress': [{'from': sources}]}})
    return resources


def manifest(deployment, ingress=None):
    """(text to apply, digest to record). The digest covers the redacted rendering: it changes with any secret version,
    but never depends on a secret's value."""
    dump = lambda redact: json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': render(deployment, ingress, redact)},
                                     sort_keys=True, separators=(',', ':'))
    return dump(False), hashlib.sha256(dump(True).encode()).hexdigest()


# ---------------------------------------------------------------------------- diagnosis
def _problem(pod, kind, message, hint):
    return {'pod': pod, 'kind': kind, 'message': (message or '')[:400], 'hint': hint}


def diagnose(pods, settings, image):
    """Turn pod status into the most likely cause and a concrete next step for the project owner."""
    problems = []
    for pod in pods.get('items', []):
        name, status = pod['metadata']['name'], pod.get('status', {})
        for condition in status.get('conditions', []):
            if condition.get('type') == 'PodScheduled' and condition.get('status') == 'False':
                problems.append(_problem(name, 'unschedulable', condition.get('message'),
                    'The cluster has no room for this pod. Lower replicas, CPU or memory, or add cluster capacity.'))
        for container in status.get('containerStatuses', []):
            waiting = (container.get('state') or {}).get('waiting') or {}
            last = (container.get('lastState') or {}).get('terminated') or {}
            reason = waiting.get('reason', '')
            if reason in ('ErrImagePull', 'ImagePullBackOff', 'InvalidImageName'):
                problems.append(_problem(name, 'image_pull', waiting.get('message'),
                    f'The cluster could not download {image}. Check that the registry is reachable from the cluster and the image exists.'))
            elif reason in ('CreateContainerConfigError', 'CreateContainerError', 'RunContainerError'):
                problems.append(_problem(name, 'container_config', waiting.get('message'),
                    'Kubernetes could not start the container with this configuration.'))
            elif last.get('reason') == 'OOMKilled':
                problems.append(_problem(name, 'out_of_memory', f"Killed after exceeding {settings['memory_mib']} MiB",
                    f"The app used more than its {settings['memory_mib']} MiB memory limit. Increase memory in the project settings."))
            elif reason == 'CrashLoopBackOff' or last.get('exitCode') not in (None, 0):
                finished = last.get('exitCode') == 0
                problems.append(_problem(name, 'crashing', f"Exited with code {last.get('exitCode')} ({last.get('reason') or 'Error'}); "
                                         f"restarted {container.get('restartCount', 0)} time(s)",
                    'The start command finishes instead of keeping a web server running (it exited without an error). '
                    f"Start a server that listens on port {settings['port']}, for example with gunicorn or uvicorn, "
                    'or set the web: command in a Procfile.' if finished else
                    'The app keeps exiting. The last log lines below usually show why: a missing setting, a wrong start command or a dependency error.'))
            elif container.get('started') and not container.get('ready'):
                problems.append(_problem(name, 'not_ready', f"Running but not ready",
                    f"The app runs, but GET {settings['readiness_path']} on port {settings['port']} is not returning success. "
                    f"Make sure the app listens on port {settings['port']} (it receives PORT={settings['port']}) and answers that path with HTTP 200."))
            elif not container.get('started') and (container.get('state') or {}).get('running'):
                problems.append(_problem(name, 'starting', 'Container is running but has not passed its startup check',
                    f"GET {settings['health_path']} on port {settings['port']} has not succeeded yet. If the app's log lines below show an "
                    'error, it is answering but failing; otherwise check the health check path and port.'))
    order = ['image_pull', 'container_config', 'out_of_memory', 'crashing', 'unschedulable', 'not_ready', 'starting']
    problems.sort(key=lambda p: order.index(p['kind']))
    if not problems:
        summary = 'The new version did not become ready in time, and no specific cause was visible in pod status.'
    else:
        summary = problems[0]['hint']
    return {'summary': summary, 'cause': problems[0]['kind'] if problems else 'timeout', 'problems': problems[:10]}


# ---------------------------------------------------------------------------- release checks
def percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[min(len(ordered) - 1, max(0, round(fraction * len(ordered) + 0.5) - 1))]


# A few 4xx answers are normal (a bot path, a missing favicon), so they are not errors. But when nearly every request
# is refused (wrong check path, sign-in required, host name rejected) the version is not serving anyone.
MAX_CLIENT_ERROR_PERCENT = 90


def evaluate(samples, settings):
    """samples: [(status or None, seconds)]. Errors are 5xx, timeouts and connection failures; 4xx is the app's answer,
    unless nearly all responses are 4xx."""
    total = len(samples)
    errors = sum(1 for status, _ in samples if status is None or status >= 500)
    client_errors = sum(1 for status, _ in samples if status is not None and 400 <= status < 500)
    client_percent = round(100 * client_errors / total, 1) if total else 0.0
    latencies = [seconds * 1000 for status, seconds in samples if status is not None]
    error_percent = round(100 * errors / total, 1) if total else 100.0
    p95 = percentile(latencies, 0.95)
    p50 = percentile(latencies, 0.50)
    statuses = {}
    for status, _ in samples:
        key = str(status) if status is not None else 'no response'
        statuses[key] = statuses.get(key, 0) + 1
    error_ok = error_percent <= settings['max_error_percent']
    latency_ok = p95 is not None and p95 <= settings['max_p95_ms']
    answering_ok = client_percent < MAX_CLIENT_ERROR_PERCENT
    result = {'path': settings['check_path'], 'requests': total, 'errors': errors, 'error_percent': error_percent,
              'client_errors': client_errors,
              'p50_ms': round(p50) if p50 is not None else None, 'p95_ms': round(p95) if p95 is not None else None,
              'max_error_percent': settings['max_error_percent'], 'max_p95_ms': settings['max_p95_ms'],
              'statuses': statuses, 'passed': error_ok and latency_ok and answering_ok}
    problems = []
    if not error_ok:
        problems.append(f"{error_percent}% of {total} requests to {settings['check_path']} failed (limit {settings['max_error_percent']}%)")
    if not latency_ok:
        problems.append(f"95% of responses took up to {round(p95) if p95 is not None else 'n/a'} ms (limit {settings['max_p95_ms']} ms)")
    if not answering_ok:
        common = max((s for s in statuses if s.startswith('4')), key=statuses.get)
        problems.append(f"{client_percent}% of {total} requests to {settings['check_path']} were refused (mostly HTTP {common}). "
                        f"Use a check path that answers without signing in, and allow the public host name")
    result['summary'] = ('Release check passed: ' if result['passed'] else 'Release check failed: ') + (
        '; '.join(problems) if problems else f"{error_percent}% errors, p95 {result['p95_ms']} ms over {total} requests")
    return result
