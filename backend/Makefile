# Backend build for decky-streamer
current_dir = $(shell pwd)
container_name = decky-streamer-backend

.PHONY: all
all:
	docker build --platform linux/amd64 -t $(container_name) .
	docker run --rm --platform linux/amd64 -i -v $(current_dir):/backend -v $(current_dir)/out:/backend/out --entrypoint /backend/entrypoint.sh $(container_name)

rebuild:
	docker rmi $(container_name)
	docker build -t $(container_name) .

clean:
	rm -rf out/
