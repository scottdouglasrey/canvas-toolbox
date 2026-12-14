# Copy-ready patterns from a fictional example course design guide

## 2. Look and feel

### Type and spacing
- As written to the course (inline styles, most used first):
  - H2: `background: #2f3a4a; color: #ffffff; text-align: center; padding: 20px 0 25px; margin: 0 0 5px; font-size: min(2rem, calc(1.3rem + 1vw)); line-height: 1.2;`
  - H2: `color: #2f3a4a;`
  - H3: `color: #7a7a7a;`
  - H3: `font-size: min(1.75rem, calc(1.25rem + .5vw)); line-height: 1.2; color: #000000; text-align: center; margin-top: 14px; margin-bottom: 0px; padding-top: 14px; border-top: 1px solid #dddddd;`
  - H4: `color: #2f3a4a;`
- Content width: `max-width: 1000px; display: flow-root;` written inline on the wrapper div. The home page is full width.

## Copy-ready patterns

### H2 heading

```html
<h2 style="background: #2f3a4a; color: #ffffff; text-align: center; padding: 20px 0 25px; margin: 0 0 5px; font-size: min(2rem, calc(1.3rem + 1vw)); line-height: 1.2;">Heading text</h2>
```

### H3 heading

```html
<h3 style="color: #7a7a7a;">Heading text</h3>
```

### H4 heading

```html
<h4 style="color: #2f3a4a;">Heading text</h4>
```

### Button (homepage navigation)

```html
<a href="/courses/COURSE_ID/modules/ID" style="flex: 1 1 auto; margin: 10px; display: flex; justify-content: center; align-items: center; text-align: center; background: #2f3a4a; color: #ffffff; padding: 8px 14px; height: 40px; border-radius: 3px; text-decoration: none; line-height: 22px;">Start Here</a>
```

### Button (homepage week tile)

```html
<a href="/courses/COURSE_ID/modules/ID" style="flex: 0 1 auto; width: calc(100% / 7 - 20px); margin: 5px; padding: 5px 5px 3px; display: block; text-align: center; background: #2f3a4a; color: #ffffff; border-radius: 3px; text-decoration: none; font-size: 1.8em; white-space: nowrap;">01</a>
```

### Table

```html
<table style="width: 100%; border-collapse: collapse;">
<thead><tr><th scope="col" style="padding: 8px 12px; text-align: left; vertical-align: top; border: 1px solid #cccccc; background-color: #f2f2f2;">Column</th></tr></thead>
<tbody><tr><td style="padding: 8px 12px; border: 1px solid #cccccc;">Cell</td></tr></tbody>
</table>
```

### H3 heading with divider

```html
<h3 style="font-size: min(1.75rem, calc(1.25rem + .5vw)); line-height: 1.2; color: #000000; text-align: center; margin-top: 14px; margin-bottom: 0px; padding-top: 14px; border-top: 1px solid #dddddd;">Heading text</h3>
```
