// Docker Hub credentials live in HashiCorp Vault; Jenkins reads them through its AppRole.
def vaultConfig = [vaultUrl: 'http://127.0.0.1:8200', vaultCredentialId: 'vault-approle', engineVersion: 2]
def dockerhubUser = [[path: 'secret/fraudshield/dockerhub', secretValues: [
    [envVar: 'DOCKERHUB_USER', vaultKey: 'username']]]]
def dockerhubLogin = [[path: 'secret/fraudshield/dockerhub', secretValues: [
    [envVar: 'DOCKERHUB_USER', vaultKey: 'username'],
    [envVar: 'DOCKERHUB_TOKEN', vaultKey: 'token']]]]

pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '20'))
        timeout(time: 30, unit: 'MINUTES')
    }

    triggers {
        githubPush()
    }

    environment {
        APP_URL  = 'http://192.168.49.2:30080'
        GITLEAKS = 'zricethezav/gitleaks:v8.30.1'
        TRIVY    = 'aquasec/trivy:0.77.0'
    }

    stages {
        stage('Secret scan') {
            steps {
                // scans every commit, so a secret removed later is still caught
                sh 'docker run --rm -v "$WORKSPACE:/repo:ro" "$GITLEAKS" git /repo --no-banner --redact'
            }
        }

        stage('Unit tests') {
            steps {
                sh '''
                    python3 -m venv .venv
                    .venv/bin/pip install -q -r requirements-dev.txt
                    .venv/bin/pytest -q --junitxml=reports/tests.xml
                '''
            }
            post {
                always {
                    junit 'reports/tests.xml'
                }
            }
        }

        stage('Train model') {
            steps {
                sh '''
                    .venv/bin/python -m ml.generate_data
                    .venv/bin/python -m ml.train
                '''
                archiveArtifacts artifacts: 'artifacts/metrics.json'
            }
        }

        stage('Model quality gate') {
            steps {
                // must meet the thresholds and must not be worse than the model in production
                sh '.venv/bin/python -m ml.evaluate --baseline "$APP_URL/model-info"'
            }
        }

        stage('Build images') {
            steps {
                script {
                    withVault(configuration: vaultConfig, vaultSecrets: dockerhubUser) {
                        env.REGISTRY_USER = env.DOCKERHUB_USER
                    }
                    env.IMAGE_TAG = "${env.BUILD_NUMBER}-${env.GIT_COMMIT.substring(0, 7)}"
                    env.API_IMAGE = "${env.REGISTRY_USER}/fraudshield-api"
                    env.SIM_IMAGE = "${env.REGISTRY_USER}/fraudshield-simulator"
                }
                sh '''
                    docker build --build-arg APP_VERSION="$IMAGE_TAG" -t "$API_IMAGE:$IMAGE_TAG" -t "$API_IMAGE:latest" .
                    docker build -f simulator/Dockerfile -t "$SIM_IMAGE:$IMAGE_TAG" -t "$SIM_IMAGE:latest" .
                '''
            }
        }

        stage('Image scan') {
            steps {
                sh '''
                    mkdir -p reports
                    trivy() {
                        docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
                            -v trivy-cache:/root/.cache "$TRIVY" image --quiet --scanners vuln --ignore-unfixed "$@"
                    }
                    for image in "$API_IMAGE:$IMAGE_TAG" "$SIM_IMAGE:$IMAGE_TAG"; do
                        name=$(basename "${image%%:*}")
                        # full report of high and critical issues, kept with the build
                        trivy --severity HIGH,CRITICAL --format table "$image" | tee "reports/trivy-$name.txt"
                        # a fixable critical vulnerability stops the release
                        trivy --severity CRITICAL --exit-code 1 "$image" > /dev/null
                    done
                '''
            }
            post {
                always {
                    archiveArtifacts artifacts: 'reports/trivy-*.txt', allowEmptyArchive: true
                }
            }
        }

        stage('Push to Docker Hub') {
            steps {
                withVault(configuration: vaultConfig, vaultSecrets: dockerhubLogin) {
                    sh '''
                        set +x
                        # a brief network or DNS hiccup should not fail a release
                        with_retries() {
                            attempt=1
                            until "$@"; do
                                [ "$attempt" -ge 3 ] && return 1
                                attempt=$((attempt + 1))
                                echo "retrying in 10s (attempt $attempt of 3)"
                                sleep 10
                            done
                        }
                        login() {
                            printf '%s' "$DOCKERHUB_TOKEN" | tr -d '\\r\\n' | docker login -u "$DOCKERHUB_USER" --password-stdin
                        }
                        with_retries login
                        for image in "$API_IMAGE" "$SIM_IMAGE"; do
                            with_retries docker push "$image:$IMAGE_TAG"
                            with_retries docker push "$image:latest"
                        done
                    '''
                }
            }
            post {
                always {
                    sh 'docker logout'
                }
            }
        }

        stage('Deploy') {
            steps {
                dir('ansible') {
                    sh 'ansible-playbook deploy.yml -e registry_user="$REGISTRY_USER" -e image_tag="$IMAGE_TAG"'
                }
            }
        }
    }

    post {
        success {
            echo "Build ${env.IMAGE_TAG} is live at ${env.APP_URL}"
        }
        cleanup {
            sh '''
                [ -n "$IMAGE_TAG" ] || exit 0
                docker image rm "$API_IMAGE:$IMAGE_TAG" "$SIM_IMAGE:$IMAGE_TAG" > /dev/null 2>&1 || true
            '''
        }
    }
}
