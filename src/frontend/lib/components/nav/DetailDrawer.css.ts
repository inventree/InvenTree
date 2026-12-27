import { style } from '@vanilla-extract/css';

export const flex = style({
  display: 'flex',
  flex: 1,
  // Allow flex children to shrink below their intrinsic content width,
  // otherwise long unbreakable content (e.g. setting values) widens the drawer
  minWidth: 0
});
