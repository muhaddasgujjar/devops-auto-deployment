"""Per-project Kubernetes resources and plain-language diagnosis of failed rollouts. Pure functions."""
import hashlib
import json

MANAGED = 'release-lab'


def namespace_for(slug):
    return 'rl-' + slug


def render(deployment):
    """Resources for one project version. Deterministic: the same deployment always renders identically."""
    slug, number, settings = deployment['project'], deployment['number'], deployment['settings']
    ns, port = namespace_for(slug), settings['port']
    selector = {'app.kubernetes.io/name': slug}
    labels = {**selector, 'app.kubernetes.io/managed-by': MANAGED}
    env = dict(settings.get('env') or {})
    env.setdefault('PORT', str(port))   # many frameworks read PORT; an explicit project value wins
    cpu, memory, replicas = settings['cpu_millicores'], settings['memory_mib'], settings['replicas']
    probe = lambda path, **extra: {'httpGet': {'path': path, 'port': 'http'}, 'timeoutSeconds': 3, **extra}
    pod_labels = {**labels, 'release-lab/deployment': str(number), 'release-lab/build': str(deployment['build_number'])}
    return [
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
                          'env': [{'name': k, 'value': v} for k, v in sorted(env.items())],
                          'startupProbe': probe(settings['health_path'], periodSeconds=2, failureThreshold=45),
                          'readinessProbe': probe(settings['readiness_path'], periodSeconds=5, failureThreshold=3),
                          'livenessProbe': probe(settings['health_path'], periodSeconds=10, failureThreshold=3),
                          'resources': {'requests': {'cpu': f'{max(25, cpu // 4)}m', 'memory': f'{memory}Mi'},
                                        'limits': {'cpu': f'{cpu}m', 'memory': f'{memory}Mi'}},
                          'securityContext': {'allowPrivilegeEscalation': False, 'capabilities': {'drop': ['ALL']}},
                      }]}}}},
        {'apiVersion': 'v1', 'kind': 'Service', 'metadata': {'name': 'app', 'namespace': ns, 'labels': labels},
         'spec': {'selector': selector, 'ports': [{'name': 'http', 'port': 80, 'targetPort': 'http'}]}},
        # Only same-namespace pods and namespaces labelled as ingress may connect. Egress isolation is Phase 2.
        {'apiVersion': 'networking.k8s.io/v1', 'kind': 'NetworkPolicy', 'metadata': {'name': 'app-ingress', 'namespace': ns, 'labels': labels},
         'spec': {'podSelector': {'matchLabels': selector}, 'policyTypes': ['Ingress'], 'ingress': [{'from': [
             {'podSelector': {}}, {'namespaceSelector': {'matchLabels': {'release-lab/ingress': 'true'}}}]}]}},
    ]


def manifest(deployment):
    document = {'apiVersion': 'v1', 'kind': 'List', 'items': render(deployment)}
    text = json.dumps(document, sort_keys=True, separators=(',', ':'))
    return text, hashlib.sha256(text.encode()).hexdigest()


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
                problems.append(_problem(name, 'crashing', f"Exited with code {last.get('exitCode')} ({last.get('reason') or 'Error'}); "
                                         f"restarted {container.get('restartCount', 0)} time(s)",
                    'The app keeps exiting. The last log lines below usually show why: a missing setting, a wrong start command or a dependency error.'))
            elif container.get('started') and not container.get('ready'):
                problems.append(_problem(name, 'not_ready', f"Running but not ready",
                    f"The app runs, but GET {settings['readiness_path']} on port {settings['port']} is not returning success. "
                    f"Make sure the app listens on port {settings['port']} (it receives PORT={settings['port']}) and answers that path with HTTP 200."))
            elif not container.get('started') and (container.get('state') or {}).get('running'):
                problems.append(_problem(name, 'starting', 'Container is running but has not passed its startup check',
                    f"GET {settings['health_path']} on port {settings['port']} has not succeeded yet. Check the health check path and port."))
    order = ['image_pull', 'container_config', 'out_of_memory', 'crashing', 'unschedulable', 'not_ready', 'starting']
    problems.sort(key=lambda p: order.index(p['kind']))
    if not problems:
        summary = 'The new version did not become ready in time, and no specific cause was visible in pod status.'
    else:
        summary = problems[0]['hint']
    return {'summary': summary, 'cause': problems[0]['kind'] if problems else 'timeout', 'problems': problems[:10]}
