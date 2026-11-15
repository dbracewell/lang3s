<script lang="ts">
  import { Button } from "#lib/components/ui/button/index.ts";
  import type { Attachment } from "svelte/attachments";

  interface Props {
    isManual?: boolean;
    hasNextPage: boolean;
    isFetchingNextPage: boolean;
    fetchNextPage: () => void;
  }

  let {
    isManual = false,
    hasNextPage,
    isFetchingNextPage,
    fetchNextPage,
  }: Props = $props();

  let isIntersecting = $state(false);

  // Attachment: observes the sentinel and cleans up automatically.
  const observe: Attachment<HTMLDivElement> = (node) => {
    const observer = new IntersectionObserver(
      ([entry]) => (isIntersecting = entry.isIntersecting),
      { threshold: 0.5, rootMargin: "100px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  };

  // Re-runs whenever the sentinel visibility or loading state changes, so a
  // still-visible sentinel keeps loading pages until it scrolls out of view.
  $effect(() => {
    if (isIntersecting && hasNextPage && !isFetchingNextPage && !isManual) {
      fetchNextPage();
    }
  });
</script>

<div class="flex flex-col items-center gap-4 p-4">
  <div class="h-1" {@attach observe}></div>
  {#if hasNextPage}
    <Button
      variant="ghost"
      disabled={isFetchingNextPage}
      onclick={() => fetchNextPage()}
    >
      {isFetchingNextPage ? "Loading..." : "Load more"}
    </Button>
  {/if}
</div>
