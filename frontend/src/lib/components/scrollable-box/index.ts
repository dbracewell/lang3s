import Container from "./scrollable-box-container.svelte";
import Footer from "./scrollable-box-footer.svelte";
import Header from "./scrollable-box-header.svelte";
import ScrollArea from "./scrollable-box-scroll-area.svelte";

export const ScrollableBox = {
	Container,
	Header,
	Footer,
	ScrollArea,
};

export {
	Container,
	Header,
	Footer,
	ScrollArea,
	//
	Container as ScrollableBoxContainer,
	Header as ScrollableBoxHeader,
	Footer as ScrollableBoxFooter,
	ScrollArea as ScrollableBoxScrollArea,
};
