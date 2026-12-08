SHELL := /bin/sh

.PHONY: test script yaml ansible site site-dns site-dns-dry-run pytest

test: script yaml ansible site pytest

script:
	sh -n ansible/roles/node_bond/files/node-bond-supervisor.sh

yaml:
	python3 -c "import pathlib, yaml; [yaml.safe_load(p.read_text()) for p in list(pathlib.Path('ansible').rglob('*.yml')) + list(pathlib.Path('sites').rglob('*.yaml'))]"
	python3 -c "import json, pathlib; json.loads(pathlib.Path('schema/site.schema.json').read_text())"

ansible:
	cd ansible && ANSIBLE_CONFIG=./ansible.cfg ansible-playbook -i inventory/example.yml playbooks/node-bond.yml --syntax-check
	cd ansible && ANSIBLE_CONFIG=./ansible.cfg ansible-playbook -i inventory/example.yml playbooks/observability.yml --syntax-check
	cd ansible && ANSIBLE_CONFIG=./ansible.cfg ansible-playbook -i inventory/example.yml playbooks/ingress.yml --syntax-check

site:
	PYTHONPATH=src python3 -m tollgate_ingress.cli site-validate --site sites/hermes/site.yaml
	PYTHONPATH=src python3 -m tollgate_ingress.cli site-render --site sites/hermes/site.yaml --out build/site/hermes
	PYTHONPATH=src python3 -m tollgate_ingress.cli site-dns --site sites/hermes/site.yaml --dry-run

site-dns:
	PYTHONPATH=src python3 -m tollgate_ingress.cli site-dns --site sites/hermes/site.yaml

site-dns-dry-run:
	PYTHONPATH=src python3 -m tollgate_ingress.cli site-dns --site sites/hermes/site.yaml --dry-run

pytest:
	PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider -q tests
