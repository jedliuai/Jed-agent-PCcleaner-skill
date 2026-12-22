# plan.json

```json
{
  "items": [
    {
      "group": "Video projects",
      "title": "Intermediate renders of the June travel video",
      "paths": ["D:\\Projects\\travel-june\\work", "D:\\Projects\\travel-june\\proxies"],
      "what": "Scene renders and proxies. The final cut is in the final folder. Last changed in June.",
      "consequence": "The final video stays. Editing it again means rendering for about an hour.",
      "recover": "effort",
      "lean": "delete"
    }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `group` | Heading on the page |
| `title` | What it is, in words the person would use |
| `paths` | One or more files or folders on the **same drive**, chosen and handled together |
| `what` | What is inside, when it was last used, what you checked |
| `consequence` | What stops working or is lost |
| `recover` | `easy`: can be downloaded or generated again. `effort`: possible but slow. `never`: the only copy |
| `lean` | Your suggestion: `delete`, `ask` or `keep` |
| `thumbs` | Optional. `false` turns previews off for private material |

Save it as UTF-8. Do not write sizes, dates or counts into `plan.json`; the script measures them.

Items must not overlap: if one item is `D:\Work`, no other item may be inside it. To offer part of a folder, list only the parts.

The script refuses drive roots, the Windows folder, credential folders, whole profile folders such as Downloads (list what is inside instead), and paths that go through a link.
