# check=skip=CopyIgnoredFile
# (That check does not understand the allow-list in Dockerfile.dockerignore.)

# The models, and a script that copies them to the filestore volume.
# Build with docker/models/build.py, which passes the build arguments and the "filestore" and "notices" contexts.

FROM alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e AS alpine

# Every folder in /layers becomes one layer of the image, so an upgrade downloads only the models that changed.
FROM --platform=$BUILDPLATFORM alpine AS layers
SHELL ["/bin/sh", "-euo", "pipefail", "-c"]

ARG GLINER_REVISION
WORKDIR /layers/gliner/models/files/huggingface/hub/models--knowledgator--gliner-bi-base-v2.0/snapshots/$GLINER_REVISION
ADD --chmod=644 --checksum=sha256:d18adfd5bf80874a2a9fa9c9037b16b237a8f8f530cf4471d0e11186105c7216 \
    https://huggingface.co/knowledgator/gliner-bi-base-v2.0/resolve/$GLINER_REVISION/gliner_config.json ./
ADD --chmod=644 --checksum=sha256:a5b2383eacebba61042935a5cff7000e5b6706a5295b9c865d0c62b67405f5a1 \
    https://huggingface.co/knowledgator/gliner-bi-base-v2.0/resolve/$GLINER_REVISION/pytorch_model.bin ./
ADD --chmod=644 --checksum=sha256:bc2788d5ddc9e2ced5d7a6aa695b30bb0c56751e60fd65ac595b16b9f0784812 \
    https://huggingface.co/knowledgator/gliner-bi-base-v2.0/resolve/$GLINER_REVISION/tokenizer.json ./
ADD --chmod=644 --checksum=sha256:9461a659e1103fb18ddc5fd0696137b0ff9891b15c8e9c79ef069d294846c278 \
    https://huggingface.co/knowledgator/gliner-bi-base-v2.0/resolve/$GLINER_REVISION/tokenizer_config.json ./
ADD --chmod=644 --checksum=sha256:ea97ecdbcc73713039d8d64dbb05e3689495c96657fbd9a18f5bed381be81049 \
    https://huggingface.co/knowledgator/gliner-bi-base-v2.0/resolve/$GLINER_REVISION/special_tokens_map.json ./

ARG BGE_REVISION
WORKDIR /layers/gliner/models/files/huggingface/hub/models--BAAI--bge-small-en-v1.5/snapshots/$BGE_REVISION
ADD --chmod=644 --checksum=sha256:094f8e891b932f2000c92cfc663bac4c62069f5d8af5b5278c4306aef3084750 \
    https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/$BGE_REVISION/config.json ./
ADD --chmod=644 --checksum=sha256:d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66 \
    https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/$BGE_REVISION/tokenizer.json ./
ADD --chmod=644 --checksum=sha256:9261e7d79b44c8195c1cada2b453e55b00aeb81e907a6664974b4d7776172ab3 \
    https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/$BGE_REVISION/tokenizer_config.json ./
ADD --chmod=644 --checksum=sha256:b6d346be366a7d1d48332dbc9fdf3bf8960b5d879522b7799ddba59e76237ee3 \
    https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/$BGE_REVISION/special_tokens_map.json ./
ADD --chmod=644 --checksum=sha256:07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3 \
    https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/$BGE_REVISION/vocab.txt ./

ARG FCOREF_REVISION
WORKDIR /layers/f-coref/models/files/huggingface/hub/models--biu-nlp--f-coref/snapshots/$FCOREF_REVISION
ADD --chmod=644 --checksum=sha256:2d96a29d2ebd497d34580594f40ded241440411bcd83885b89d8fbb86189bc3b \
    https://huggingface.co/biu-nlp/f-coref/resolve/$FCOREF_REVISION/config.json ./
ADD --chmod=644 --checksum=sha256:30ea6efe2bce49a857fe8aba41dcfe28b4147f77e3dec9f14100950bf4de1aa5 \
    https://huggingface.co/biu-nlp/f-coref/resolve/$FCOREF_REVISION/pytorch_model.bin ./
ADD --chmod=644 --checksum=sha256:4b0608f76bb14eda47a3492aa22b0bdf167922aada04249816950b0993364c2a \
    https://huggingface.co/biu-nlp/f-coref/resolve/$FCOREF_REVISION/tokenizer.json ./
ADD --chmod=644 --checksum=sha256:bb1975e5fd1f387d961e64ea6b674df48316f1de69169047eca851817e917ae1 \
    https://huggingface.co/biu-nlp/f-coref/resolve/$FCOREF_REVISION/tokenizer_config.json ./
ADD --chmod=644 --checksum=sha256:378eb3bf733eb16e65792d7e3fda5b8a4631387ca04d2015199c4d4f22ae554d \
    https://huggingface.co/biu-nlp/f-coref/resolve/$FCOREF_REVISION/special_tokens_map.json ./
ADD --chmod=644 --checksum=sha256:ed19656ea1707df69134c4af35c8ceda2cc9860bf2c3495026153a133670ab5e \
    https://huggingface.co/biu-nlp/f-coref/resolve/$FCOREF_REVISION/vocab.json ./
ADD --chmod=644 --checksum=sha256:fe36cab26d4f4421ed725e10a2e9ddb7f799449c603a96e7f29b5a3c82a95862 \
    https://huggingface.co/biu-nlp/f-coref/resolve/$FCOREF_REVISION/merges.txt ./

# Only the files that build.py requires. Change both together.
WORKDIR /layers/embedding/models/files/models/embedding
COPY --chmod=644 --from=filestore \
    models/embedding/README.md \
    models/embedding/config.json \
    models/embedding/model.safetensors \
    models/embedding/nli_compressed.pt \
    models/embedding/tokenizer.json \
    models/embedding/tokenizer_config.json \
    ./
WORKDIR /layers/adapters/models/files/models/adapters/phrase_chunk
COPY --chmod=644 --from=filestore \
    models/adapters/phrase_chunk/README.md \
    models/adapters/phrase_chunk/phrase_chunk.config.json \
    models/adapters/phrase_chunk/phrase_chunk_head.pt \
    ./
WORKDIR /layers/adapters/models/files/models/adapters/event_trigger
COPY --chmod=644 --from=filestore \
    models/adapters/event_trigger/event_trigger.config.json \
    models/adapters/event_trigger/event_trigger_head.pt \
    ./

WORKDIR /layers/index/models/LICENSES
COPY --chmod=644 docker/models/LICENSES/*.txt ./

ARG VERSION
WORKDIR /layers/index/models
COPY --chmod=644 --from=notices MODELS.md ./
# - refs/main tells the Hugging Face libraries which snapshot to read when they are offline.
# - Links would be left out of SHA256SUMS, so a model that is a link in the filestore stops the build.
# - With a fixed date, a layer whose files did not change keeps its digest.
RUN for snapshot in /layers/*/models/files/huggingface/hub/*/snapshots/*; do \
        mkdir "${snapshot%/snapshots/*}/refs"; \
        printf %s "${snapshot##*/}" >"${snapshot%/snapshots/*}/refs/main"; \
    done; \
    links=$(find /layers -type l); \
    [ -z "$links" ] || { echo "Links instead of files: $links" >&2; exit 1; }; \
    echo "$VERSION" >VERSION; \
    for files in /layers/*/models/files; do \
        cd "$files"; \
        find * -type f -exec sha256sum {} +; \
    done | LC_ALL=C sort -k 2 >SHA256SUMS; \
    find /layers -exec touch -d "2000-01-01 00:00:00" {} +

FROM alpine
ARG VERSION
LABEL org.opencontainers.image.version=$VERSION \
      org.opencontainers.image.licenses="CC-BY-SA-4.0 AND Apache-2.0 AND MIT"
# Nothing runs in this stage, so building for another platform needs no emulation. --link keeps each layer independent
# of the ones before it.
COPY --link --from=layers /layers/embedding/ /
COPY --link --from=layers /layers/gliner/ /
COPY --link --from=layers /layers/f-coref/ /
COPY --link --from=layers /layers/adapters/ /
COPY --link --from=layers /layers/index/ /
COPY --link --chmod=755 docker/models/sync.sh /usr/local/bin/
# An empty folder. A new volume takes over its owner, the user of the backend image.
COPY --chown=10001:10001 --from=layers /mnt/ /filestore/

VOLUME /filestore
USER 10001:10001
CMD ["sync.sh"]
