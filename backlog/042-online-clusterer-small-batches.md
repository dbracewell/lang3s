status: approved
approved_by: David Bracewell
approved_hash: 6f34537353d2dd0fbaae361cba57badb49121d7f23dbc1bdfc769f56691f404d

# 042-online-clusterer-small-batches The online clusterer works with small batches and keeps growing clusters
Depends on: none

## User story
As a Lang3s user building topics, I want the online clusterer to work with any batch size and to keep clusters that are still growing so that small batches don't crash and items aren't silently dropped.

## Acceptance criteria
- [ ] `DefaultOnlineClusterer` with `batch_size=50` (or any size from 2 to 64) chooses a reducer dimension smaller than the batch size, and processing several batches does not raise "Reducer not fitted".
- [ ] Periodic merges keep clusters smaller than `min_cluster_size`. Small clusters are dropped only in the final flush.
- [ ] An item added to a cluster before the final flush is in the final result unless its cluster is below `min_cluster_size` at flush.
- [ ] `add_item` updates the centroid as the mean of all items in the cluster, including the new one. A test with known vectors checks the exact centroid.
- [ ] No `print` remains in `ml/cluster/_online.py`.
- [ ] Ml tests cover each criterion above.

## Out of scope
- Changing the clustering algorithm or distance metric.
