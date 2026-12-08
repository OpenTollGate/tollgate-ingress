SHELL := /bin/sh

.PHONY: test script yaml ansible pytest

test: script yaml ansible pytest

script:
	sh -n ansible/roles/node_bond/files/node-bond-supervisor.sh

yaml:
	python3 -c "import pathlib, yaml; [yaml.safe_load(p.read_text()) for p in pathlib.Path('ansible').rglob('*.yml')]"

ansible:
	cd ansible && ANSIBLE_CONFIG=./ansible.cfg ansible-playbook playbooks/node-bond.yml --syntax-check

pytest:
	PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -p no:cacheprovider -q tests
