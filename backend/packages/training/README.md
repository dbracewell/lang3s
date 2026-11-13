# Download English SpaCy and default GLiNER model

python -m lang3s.nlp download

# Download specific languages

python -m lang3s.nlp download -l en,es,ja

# Download only SpaCy models (no GLiNER)

python -m lang3s.nlp download --no-ner
