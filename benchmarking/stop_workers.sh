#!/bin/bash

# Stop the workers started by workers.sh: whatever is listening on each worker port
for p in 8100 8101 8102 8103; do
  kill $(lsof -ti tcp:$p -sTCP:LISTEN) 2> /dev/null
done
echo "Stopped the workers"
