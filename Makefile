.PHONY: docker-build docker-test

docker-build:
	ENV_NAME=dev bash docker/scripts/compose.sh run --build --rm builder

docker-test:
	ENV_NAME=test bash docker/scripts/compose.sh run --build --rm tests
	ENV_NAME=test bash docker/scripts/compose.sh run --rm --user 0:0 tests python3 -m unittest tests.test_peer_identity -v
