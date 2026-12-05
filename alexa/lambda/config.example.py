# Copy of the real config.py that lives ONLY in the Alexa developer console (Code tab, folder lambda/).
# Make the real one with:  python -m tools.alexa_config   (it reads .env and writes alexa/lambda/config.py, git-ignored)

HUB_CONNECTION_STRING = "Endpoint=https://<hub>.webpubsub.azure.com;AccessKey=<key>;Version=1.0;"

# Optional: only these Alexa user ids may send commands (empty = anyone your skill is enabled for; while the skill
# stays in Development, that is only your own Amazon account). A refused id is printed in CloudWatch logs.
ALLOWED_USER_IDS = []
