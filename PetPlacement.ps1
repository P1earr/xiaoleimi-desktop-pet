function Limit-PetCoordinate($Value, $Minimum, $Maximum) {
    [Math]::Max($Minimum, [Math]::Min($Value, $Maximum))
}

function Get-PetGeometry {
    if (!$window.IsVisible -or !$pet.ActualHeight -or !$window.ActualWidth) { return }
    $handle = [Windows.Interop.WindowInteropHelper]::new($window).Handle
    $frame = [PetScreen]::WindowBounds($handle)
    if ($frame.Width -le 0 -or $frame.Height -le 0) { return }
    $scaleX = $frame.Width / $window.ActualWidth
    $scaleY = $frame.Height / $window.ActualHeight
    $position = $pet.TranslatePoint([Windows.Point]::new($pet.ActualWidth / 2, 0), $window)
    $x = $frame.Left + $position.X * $scaleX
    $y = $frame.Top + $position.Y * $scaleY
    $centerY = $y + $pet.ActualHeight * $scaleY / 2
    $work = [PetScreen]::WorkArea([int]$x, [int]$centerY)
    if ($work.Width -le 0 -or $work.Height -le 0) { return }
    @{
        Handle = $handle; Frame = $frame; Work = $work; ScaleX = $scaleX; ScaleY = $scaleY
        X = $x; Y = $y; Below = $centerY -lt ($work.Top + $work.Height / 2)
    }
}

function Move-PetAnchor($Geometry, $X, $Y, $Work) {
    if (!$Geometry -or $Work.Width -le 0 -or $Work.Height -le 0) { return }
    # Include the hover scale and the fully expanded first-level dock in the drag bounds.
    $side = ($pet.ActualWidth * 1.055 / 2 + 7) * $Geometry.ScaleX
    $top = 7 * $Geometry.ScaleY
    $bottom = ($pet.ActualHeight + $petToolbarHeight + 7) * $Geometry.ScaleY
    $x = Limit-PetCoordinate $X ($Work.Left + $side) ($Work.Right - $side)
    $y = Limit-PetCoordinate $Y ($Work.Top + $top) ($Work.Bottom - $bottom)
    $left = [int]($Geometry.Frame.Left + $x - $Geometry.X)
    $top = [int]($Geometry.Frame.Top + $y - $Geometry.Y)
    if ($left -ne $Geometry.Frame.Left -or $top -ne $Geometry.Frame.Top) {
        [PetScreen]::Move($Geometry.Handle, $left, $top)
    }
    Update-PetEdgeLayout
}

function Get-PetLayerLeft($Geometry, $Width) {
    $gap = 6 * $Geometry.ScaleX
    Limit-PetCoordinate ($Geometry.X - $Width / 2) ($Geometry.Work.Left + $gap) ($Geometry.Work.Right - $gap - $Width)
}

function Set-PetVerticalTarget($Name, $Element, $Property, $Position, $Animate) {
    $previous = $view.verticalTargets[$Name]
    if ($null -ne $previous -and [Math]::Abs($previous - $Position) -lt .15) { return }
    $view.verticalTargets[$Name] = $Position
    if ($Animate -and $null -ne $previous) {
        Invoke-PetTween $Element $Property $Position 270
    } else {
        $Element.BeginAnimation($Property, $null)
        $Element.SetValue($Property, [double]$Position)
    }
}

function Update-PetEdgeLayout([switch]$ResizingNotice) {
    $geometry = Get-PetGeometry
    if (!$geometry) { return }
    $view.edgeGeometry = $geometry
    $reminderSelector.Margin = if ($geometry.Below) { [Windows.Thickness]::new(8,12,8,15) }
        else { [Windows.Thickness]::new(8,15,8,12) }
    $maxWidth = [Math]::Max(92, ($geometry.Work.Width / $geometry.ScaleX) - 12)
    $dock.MaxWidth = $maxWidth
    $panel.MaxWidth = $maxWidth
    $reminderRoot.MaxWidth = $maxWidth
    $stackView.MaxWidth = [Math]::Max(64, $maxWidth - 40)
    $dockWidth = $dock.ActualWidth * $geometry.ScaleX
    $dockPlacement.X = ((Get-PetLayerLeft $geometry $dockWidth) + $dockWidth / 2 - $geometry.X) / $geometry.ScaleX
    $draftAbove = $view.dockShape -eq 'draft' -and !$geometry.Below
    $dockY = if ($draftAbove) { -($pet.ActualHeight + $petToolbarHeight + 7) } else { 0 }
    Set-PetVerticalTarget 'dock' $dockPlacement ([Windows.Media.TranslateTransform]::YProperty) $dockY $true

    $panelWidth = [Math]::Min($panel.Width, $maxWidth) * $geometry.ScaleX
    $panelPlacement.X = ((Get-PetLayerLeft $geometry $panelWidth) + $panelWidth / 2 - $geometry.X) / $geometry.ScaleX
    $afterDock = $pet.ActualHeight + $petToolbarHeight + 7
    $panelOffset = if ($geometry.Below) { $afterDock }
        elseif ($draftAbove) { -($petToolbarHeight + $panel.Height + 14) }
        else { -($panel.Height + 3) }
    $preferredPanelTop = $geometry.Y + $panelOffset * $geometry.ScaleY
    $panelHeight = $panel.Height * $geometry.ScaleY
    $top = Limit-PetCoordinate $preferredPanelTop $geometry.Work.Top ($geometry.Work.Bottom - $panelHeight)
    Set-PetVerticalTarget 'notice' $panelPlacement ([Windows.Media.TranslateTransform]::YProperty) (
        ($top - $geometry.Frame.Top) / $geometry.ScaleY) ($panel.IsHitTestVisible -and !$ResizingNotice)
    $panelFrame.RenderTransformOrigin = [Windows.Point]::new(.5, [int](!$geometry.Below))

    $space = if ($geometry.Below) { ($geometry.Work.Bottom - $geometry.Y) / $geometry.ScaleY - $afterDock }
        else { ($geometry.Y - $geometry.Work.Top) / $geometry.ScaleY - 7 }
    $reminderListView.MaxHeight = Limit-PetCoordinate ($space - 30) 55 292
    if ($stackView.Tag -ne $geometry.Below) {
        $stackView.Tag = $geometry.Below
        $alignment = if ($geometry.Below) { 'Top' } else { 'Bottom' }
        $stackFront.VerticalAlignment = $alignment
        $stackRearOne.VerticalAlignment = $alignment
        $stackRearTwo.VerticalAlignment = $alignment
        if ($geometry.Below) {
            $stackRearOne.Margin = [Windows.Thickness]::new(7, 6, 7, 0)
            $stackRearTwo.Margin = [Windows.Thickness]::new(15, 11, 15, 0)
        } else {
            $stackRearOne.Margin = [Windows.Thickness]::new(7, 0, 7, 6)
            $stackRearTwo.Margin = [Windows.Thickness]::new(15, 0, 15, 11)
        }
    }
    # The offset carries the slide progress so WPF repositions the popup HWND on every frame.
    Set-PetVerticalTarget 'popup' $reminderPopup ([Windows.Controls.Primitives.Popup]::VerticalOffsetProperty) (
        [int]$geometry.Below) $reminderPopup.IsOpen
    $positionKey = "$($geometry.X)|$($geometry.Y)|$($geometry.Below)|$($geometry.Work.Left)|$($geometry.Work.Top)|$($geometry.Work.Right)|$($geometry.Work.Bottom)"
    if ($positionKey -ne $view.edgeKey) {
        $view.edgeKey = $positionKey
        if ($reminderPopup.IsOpen) {
            # Changing an offset makes WPF run custom placement after its target has moved.
            $reminderPopup.HorizontalOffset = if ($reminderPopup.HorizontalOffset -eq 0) { .01 } else { 0 }
        }
        if ($quota.window -and $quota.window.IsVisible) { Move-PetQuotaNearCharacter }
    }
}

function Get-PetPopupPlacement($PopupSize, $TargetSize) {
    $geometry = $view.edgeGeometry
    if (!$geometry) {
        return [Windows.Controls.Primitives.CustomPopupPlacement]::new(
            [Windows.Point]::new(($TargetSize.Width - $PopupSize.Width) / 2, $TargetSize.Height + $petToolbarHeight + 4), 'Horizontal')
    }
    $x = (Get-PetLayerLeft $geometry $PopupSize.Width) - ($geometry.X - $TargetSize.Width / 2)
    $above = -$PopupSize.Height
    $below = $TargetSize.Height + ($petToolbarHeight + 4) * $geometry.ScaleY
    $y = $above + ($below - $above) * $reminderPopup.VerticalOffset
    $y = Limit-PetCoordinate $y ($geometry.Work.Top - $geometry.Y) ($geometry.Work.Bottom - $geometry.Y - $PopupSize.Height)
    [Windows.Controls.Primitives.CustomPopupPlacement]::new([Windows.Point]::new($x, $y), 'Horizontal')
}

function Move-PetQuotaNearCharacter {
    $geometry = $view.edgeGeometry
    if (!$geometry -or !$window.IsVisible -or !$quota.window.IsVisible) { return }
    $handle = [Windows.Interop.WindowInteropHelper]::new($quota.window).Handle
    $bounds = [PetScreen]::WindowBounds($handle)
    if ($bounds.Width -le 0 -or $bounds.Height -le 0) { return }
    $left = Get-PetLayerLeft $geometry $bounds.Width
    $y = if ($geometry.Below) { $geometry.Y + ($pet.ActualHeight + $petToolbarHeight + 7) * $geometry.ScaleY }
        else { $geometry.Y - $bounds.Height - 7 * $geometry.ScaleY }
    $top = Limit-PetCoordinate $y $geometry.Work.Top ($geometry.Work.Bottom - $bounds.Height)
    if ([int]$left -ne $bounds.Left -or [int]$top -ne $bounds.Top) { [PetScreen]::Move($handle, [int]$left, [int]$top) }
}
